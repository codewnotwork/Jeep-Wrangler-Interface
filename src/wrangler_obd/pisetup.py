"""Install the in-Jeep logger on a Raspberry Pi from the PC, with one button in the app.

The app's "In-Jeep logger" tab calls ``install``. It signs in to the Pi
over the home network (SSH, with the user name and password chosen in
Raspberry Pi Imager), copies this app's own ``wrangler_obd`` files across,
writes the logger's settings (including the pairing code, so the Pi's
drives are accepted by this PC) and runs ``pi/install.sh`` there, which
sets up the background service and the SD card protections, then restarts
the Pi.

SSH is done with the ``paramiko`` package, installed on first use.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import platform
import posixpath
import re
import shlex
import site
import socket
import subprocess
import sys
import threading
import time
from importlib import resources
from pathlib import Path
from typing import Callable, Protocol

from . import __version__, receiver, sync, updater, vehicles

PACKAGE_DIR = Path(__file__).resolve().parent
APP_DIR = PACKAGE_DIR.parents[1]
REMOTE_TMP = "/tmp/wrangler-install"
POWER_CHOICES = ("lifepo4wered", "none")
BUILD_FILE = "build.json"     #: which build the Pi has, read back in its check-ins
CONNECT_TRIES = 3
CONNECT_WAIT_S = 10.0
KEEPALIVE_S = 15              #: a dropped connection is noticed instead of waited on forever
SILENT_LIMIT_S = 600.0        #: the Pi printing nothing for this long stops the install with a message


class SetupError(RuntimeError):
    pass


class Remote(Protocol):
    def put(self, data: bytes, path: str) -> None: ...

    def run(self, command: str, stdin: str = "", echo: Callable[[str], None] = print) -> int: ...

    def close(self) -> None: ...


def ensure_paramiko(echo: Callable[[str], None]):
    try:
        return importlib.import_module("paramiko")
    except ImportError:
        pass
    echo("Installing the SSH helper (paramiko), once. This takes a minute…")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for extra in ([], ["--user"]):
        proc = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *extra, "paramiko"],
                              capture_output=True, text=True, creationflags=flags)
        if proc.returncode == 0:
            break
    else:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
        raise SetupError("could not install paramiko: " + " / ".join(tail))
    site.addsitedir(site.getusersitepackages())
    importlib.invalidate_caches()
    return importlib.import_module("paramiko")


class SshRemote:
    def __init__(self, host: str, user: str, password: str, echo: Callable[[str], None],
                 cancel: threading.Event | None = None) -> None:
        paramiko = ensure_paramiko(echo)
        self.cancel = cancel or threading.Event()
        for attempt in range(1, CONNECT_TRIES + 1):
            client = paramiko.SSHClient()
            # A Pi on the home network, set up minutes ago: there is no known key to check against yet.
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                client.connect(host, username=user, password=password, timeout=15, banner_timeout=30,
                               auth_timeout=30, allow_agent=False, look_for_keys=False)
                break
            except paramiko.AuthenticationException as exc:
                client.close()
                raise SetupError("the Pi did not accept that user name and password") from exc
            except (OSError, paramiko.SSHException) as exc:
                client.close()
                if attempt == CONNECT_TRIES:
                    raise SetupError(
                        f"could not reach the Pi at {host} after {CONNECT_TRIES} tries ({exc}). Check it has been "
                        "on for 3 minutes, is near the WiFi, and that the name matches the one set in Raspberry "
                        "Pi Imager"
                    ) from exc
                echo(f"No answer from {host} yet ({exc}). Trying again in {CONNECT_WAIT_S:.0f} s "
                     f"(try {attempt + 1} of {CONNECT_TRIES})…")
                if self.cancel.wait(CONNECT_WAIT_S):
                    raise SetupError("stopped from the app") from exc
        self.client = client
        client.get_transport().set_keepalive(KEEPALIVE_S)
        self.sftp = client.open_sftp()
        self.sftp.get_channel().settimeout(120)

    def put(self, data: bytes, path: str) -> None:
        with self.sftp.open(path, "wb") as fh:
            fh.write(data)

    def run(self, command: str, stdin: str = "", echo: Callable[[str], None] = print) -> int:
        chan = self.client.get_transport().open_session()
        chan.set_combine_stderr(True)
        chan.exec_command(command)
        if stdin:
            chan.sendall(stdin.encode())
        chan.shutdown_write()
        chan.settimeout(1.0)
        buf, heard = b"", time.monotonic()
        while True:
            if self.cancel.is_set():
                chan.close()
                raise SetupError("stopped from the app before the setup on the Pi finished. Press Install on "
                                 "Pi again to finish it; recorded drives are kept")
            try:
                data = chan.recv(4096)
            except socket.timeout:
                if time.monotonic() - heard >= SILENT_LIMIT_S:
                    chan.close()
                    raise SetupError(
                        f"the Pi sent nothing for {SILENT_LIMIT_S / 60:.0f} minutes, so the install was stopped "
                        "(the WiFi may have dropped, or a download stalled). Press Install on Pi again; recorded "
                        "drives are kept"
                    ) from None
                continue
            if not data:
                break
            heard = time.monotonic()
            buf += data
            *lines, buf = buf.split(b"\n")
            for line in lines:
                echo(line.decode("utf-8", "replace").rstrip("\r"))
        if buf:
            echo(buf.decode("utf-8", "replace"))
        return chan.recv_exit_status()

    def close(self) -> None:
        try:
            self.sftp.close()
        finally:
            self.client.close()


def local_addresses() -> list[str]:
    """This PC's addresses on the home network, given to the Pi as a first guess."""
    found = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.1.1", 9))  # picks the interface used for the LAN; nothing is sent
        found.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    return [a for a in dict.fromkeys(found) if not a.startswith("127.")]


def mac_for_address(ipconfig_text: str, address: str) -> str:
    """The network card address (MAC) of the adapter holding ``address``, from ``ipconfig /all`` output."""
    for block in re.split(r"\r?\n(?=\S)", ipconfig_text):
        if re.search(rf"IPv4 Address[ .]*:\s*{re.escape(address)}\b", block):
            m = re.search(r"Physical Address[ .]*:\s*([0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5})", block)
            if m:
                return m.group(1).upper()
    return ""


VIRTUAL = re.compile(r"virtual|hyper-v|vmware|vbox|virtualbox|bluetooth|tap-|wan miniport|loopback|vpn", re.I)


def wired_mac(ipconfig_text: str) -> str:
    """The MAC of a connected wired (Ethernet) card, from ``ipconfig /all`` output; '' if none.
    Wake-on-LAN is dependable on a wired card and not on WiFi, so a connected cable is preferred."""
    for block in re.split(r"\r?\n(?=\S)", ipconfig_text):
        if not block.startswith("Ethernet adapter") or "Media disconnected" in block or VIRTUAL.search(block):
            continue
        ip = re.search(r"IPv4 Address[ .]*:\s*(\d+\.\d+\.\d+\.\d+)", block)
        mac = re.search(r"Physical Address[ .]*:\s*([0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5})", block)
        if ip and mac and not ip.group(1).startswith("169.254."):
            return mac.group(1).upper()
    return ""


def local_mac() -> str:
    """This PC's network card address on the home network, for Wake-on-LAN: a connected wired card
    if there is one, else the card that holds this PC's address. Windows only; '' if unknown."""
    if platform.system() != "Windows":
        return ""
    addresses = local_addresses()
    if not addresses:
        return ""
    try:
        out = subprocess.run(["ipconfig", "/all"], capture_output=True, text=True, timeout=10,
                             creationflags=0x08000000).stdout  # CREATE_NO_WINDOW
    except (OSError, subprocess.SubprocessError):
        return ""
    return wired_mac(out) or mac_for_address(out, addresses[0])


def package_files() -> dict[str, bytes]:
    """The files the Pi needs: this app's Python modules (the same version as the PC's)."""
    files = {f"wrangler_obd/{p.name}": p.read_bytes() for p in sorted(PACKAGE_DIR.glob("*.py"))}
    from . import cars

    files["wrangler_obd/cars.py"] = cars.for_the_pi()  # the car files, as the one .py file the Pi's update can carry
    for name in ("install.sh", "wrangler-logger.service", "wrangler-live.service", "wrangler-survey-once.service",
                 "wrangler-update-check.sh"):
        data = resources.files("wrangler_obd").joinpath("pi", name).read_bytes()
        files[f"pi/{name}"] = data.replace(b"\r\n", b"\n")  # a Windows copy may have CRLF line ends; bash can't run those
    files[f"wrangler_obd/{BUILD_FILE}"] = json.dumps(build_info(files)).encode()
    return files


def build_id(files: dict[str, bytes]) -> str:
    """A short fingerprint of exactly these files: the same code always gives the same id."""
    h = hashlib.sha256()
    for rel in sorted(files):
        if rel.endswith(BUILD_FILE):
            continue
        h.update(rel.encode() + b"\0" + hashlib.sha256(files[rel]).digest())
    return h.hexdigest()[:12]


def build_info(files: dict[str, bytes] | None = None) -> dict:
    """This PC's build of the logger: the fingerprint, and the GitHub commit the app was updated to."""
    if files is None:
        files = {k: v for k, v in package_files().items() if not k.endswith(BUILD_FILE)}
    commit = str(updater.installed(APP_DIR).get("commit") or "")
    pi_files = {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items() if rel.startswith("pi/")}
    return {"build": build_id(files), "version": __version__, "commit": commit[:7], "pi_files": pi_files}


def update_manifest() -> dict:
    """What the Pi needs to update itself from this PC: the build, and every Python file with its SHA-256.
    The setup files (``pi/``) are listed by hash only: a change there needs Install on Pi."""
    files = package_files()
    info = json.loads(files[f"wrangler_obd/{BUILD_FILE}"])
    code = {rel.split("/", 1)[1]: hashlib.sha256(data).hexdigest() for rel, data in files.items()
            if rel.startswith("wrangler_obd/") and not rel.endswith(BUILD_FILE)}
    return {**info, "files": code}


def package_file(name: str) -> bytes | None:
    """One of the logger's Python files by name (``carlogger.py``), or None if it isn't one."""
    if not re.fullmatch(r"[A-Za-z0-9_]+\.py", name or ""):
        return None
    path = PACKAGE_DIR / name
    if path.is_file():
        return path.read_bytes()
    return package_files().get(f"wrangler_obd/{name}")  # cars.py is made for the Pi: no such file here


def pc_public_key(echo: Callable[[str], None] = print, home: Path | None = None) -> str:
    """This PC's SSH public key, made once if there is none (so the PC can log in to the Pi
    without the password, for live sessions). Empty if this PC has no ssh-keygen."""
    ssh_dir = (home or Path.home()) / ".ssh"
    for name in ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub"):
        if (ssh_dir / name).exists():
            return (ssh_dir / name).read_text(encoding="utf-8").strip()
    try:
        ssh_dir.mkdir(mode=0o700, exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "wrangler-pc",
                        "-f", str(ssh_dir / "id_ed25519")], capture_output=True, timeout=60, check=True,
                       creationflags=0x08000000 if platform.system() == "Windows" else 0)
        echo("Made a login key for this PC (for live sessions with the Pi).")
        return (ssh_dir / "id_ed25519.pub").read_text(encoding="utf-8").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def logger_config(data_dir: Path, power: str, settings: dict, speed_factor: float, wake_mac: str = "") -> dict:
    return {
        # Which car this Pi rides in: its profile (vehicles.py) and the pairing code that files its
        # drives in this car's folder on the PC.
        "vehicle": vehicles.current().key,
        "token": receiver.pairing_token(data_dir),
        "pc_hosts": local_addresses(),
        "wake_mac": wake_mac,
        "receiver_port": sync.HTTP_PORT,
        "discovery_port": sync.DISCOVERY_PORT,
        "power": power,
        "speed_factor": round(speed_factor, 4),
        "tires": {"tire_in": settings.get("tire_in"), "pcm_tire_in": settings.get("pcm_tire_in")},
    }


def install(host: str, user: str, password: str, power: str, data_dir: Path, settings: dict,
            speed_factor: float, echo: Callable[[str], None] = print,
            connect: Callable[..., Remote] | None = None, wake_mac: str = "",
            pc_key: Callable[[], str] | None = None, cancel: threading.Event | None = None) -> None:
    host, user, wake_mac = host.strip(), user.strip(), wake_mac.strip()
    if wake_mac and sync.parse_mac(wake_mac) is None:
        raise SetupError(f"{wake_mac!r} doesn't look like a network card address (like A1-B2-C3-D4-E5-F6)")
    if not host or not user or not password:
        raise SetupError("fill in the Pi's name, user name and password")
    if power not in POWER_CHOICES:
        raise SetupError(f"unknown power board {power!r}")
    echo(f"Connecting to {host} as {user}…")
    remote = connect(host, user, password, echo) if connect else SshRemote(host, user, password, echo, cancel)
    try:
        echo("Connected. Copying the logger to the Pi…")
        remote.run(f"rm -rf {REMOTE_TMP} && mkdir -p {REMOTE_TMP}/wrangler_obd {REMOTE_TMP}/pi", echo=lambda _: None)
        for rel, data in package_files().items():
            remote.put(data, posixpath.join(REMOTE_TMP, rel))
        config = logger_config(data_dir, power, settings, speed_factor, wake_mac)
        if wake_mac:
            echo(f"The Pi will wake this PC ({wake_mac}) when it has drives to send.")
        remote.put(json.dumps(config, indent=2).encode(), f"{REMOTE_TMP}/wrangler-logger.json")
        key = (pc_key or (lambda: pc_public_key(echo)))()
        if key:
            # Lets this PC log in to the Pi without the password (live sessions). Added once.
            remote.put((key + "\n").encode(), f"{REMOTE_TMP}/pc-key.pub")
            remote.run(f"mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys && "
                       f"(grep -qxF \"$(cat {REMOTE_TMP}/pc-key.pub)\" ~/.ssh/authorized_keys || "
                       f"cat {REMOTE_TMP}/pc-key.pub >> ~/.ssh/authorized_keys) && chmod 600 ~/.ssh/authorized_keys",
                       echo=lambda _: None)
            echo("This PC can now reach the Pi for live sessions without the password.")
        echo(f"Running the setup on the Pi (power board: {power}). This can take 5 to 15 minutes…")
        args = " ".join(shlex.quote(a) for a in ["--power", power])
        # sudo reads the password from the first line of input, so it never appears in a command line.
        status = remote.run(f"sudo -S -p '' bash {REMOTE_TMP}/pi/install.sh {args}", stdin=password + "\n", echo=echo)
        if status != 0:
            raise SetupError(f"the setup on the Pi stopped with an error (code {status}); see the lines above")
        echo("Done. The Pi is restarting. From now on it records every drive by itself.")
    finally:
        remote.close()
