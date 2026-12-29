"""The drive receiver: runs quietly on the PC and accepts drives from the cars' Pis.

Start it with ``python -m wrangler_obd.receiver`` (the app starts it for you,
and can add it to Windows startup). It listens on the home network for the
Pis (see ``sync.py`` for how they talk), and files each drive as a folder in
that car's own folder: ``Documents/jeep-data`` with names like
``2026-11-20 0815 jeep drive`` for the Jeep, ``Documents/trax-data`` and
``... trax drive`` for the Trax. Each holds the same report.md, report.json and
log.csv as a recording made in the app.

Only one receiver runs at a time, for every car: a second one exits quietly.
Each car has its own pairing code, in ``pi-pairing.json`` in its folder, given
to its Pi when it was set up. The code a Pi sends is what tells the receiver
which car it is, so the Pis need nothing else. A car whose Pi was set up after
the receiver started is picked up the first time its Pi (or app) calls.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import shutil
import socket
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import logbook, sync, vehicles

log = logging.getLogger("wrangler.receiver")

PAIRING_FILE = "pi-pairing.json"
STATUS_FILE = "pi-status.json"
REQUESTS_FILE = "pi-requests.json"  #: what the app wants the Pi to do, handed over in the reply to its check-in
INDEX_FILE = "pi-received.json"
DRIVE_SUFFIX = "jeep drive"  #: the Jeep's; each car's is its profile's ``drive_label``
LAUNCH_ENV = "WRANGLER_RECEIVER_LAUNCH"  #: set by whoever starts a receiver, to know it when it answers
RELOAD_GAP_S = 2.0  #: an unknown pairing code re-reads the cars' pairing files at most this often


def default_data_dir() -> Path:
    """The Jeep's folder, Documents/jeep-data (the default car's)."""
    return vehicles.data_dir(vehicles.DEFAULT)


def drive_label(data_dir: Path | None) -> str:
    """The end of the drive folder names in ``data_dir``: the label of the car whose folder it is,
    else the active car's (a folder of another name, as in the tests)."""
    name = Path(data_dir).name if data_dir else vehicles.VEHICLES[vehicles.DEFAULT].data_folder
    for v in vehicles.VEHICLES.values():
        if v.data_folder == name:
            return v.drive_label
    return vehicles.current().drive_label


def no_start_label(label: str) -> str:
    """"jeep drive" -> "jeep no start": how a key on whose engine never ran is named."""
    return label.removesuffix("drive") + "no start"


NOT_BUILT_FILE = "report-not-built.txt"


def build_from_journal(folder: Path) -> list[str]:
    """Make ``log.csv`` and the report of a drive that arrived as a journal alone. Files that are
    already there are left as they are. Returns the names written ([] when there was nothing to do)."""
    from . import journal
    from .desk import build

    folder = Path(folder)
    if (folder / "report.json").exists() or journal.find(folder) is None:
        return []
    drive = build.from_folder(folder)
    wanted = {name: text for name, text in drive.files.items() if not (folder / name).exists()}
    build.write(build.Drive(drive.header, drive.car, drive.rows, drive.report, wanted), folder)
    (folder / NOT_BUILT_FILE).unlink(missing_ok=True)
    return sorted(wanted)


def build_or_say_why_not(folder: Path) -> bool:
    """``build_from_journal``, never raising: when it can't, a note in the folder says why. The
    journal is safe either way, so the files can be made later. True when files were made."""
    try:
        made = build_from_journal(folder)
        if made:
            log.info("built %s of %s from its journal", ", ".join(made), folder.name)
        return bool(made)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not build %s from its journal: %r", folder.name, exc)
        try:
            (folder / NOT_BUILT_FILE).write_text(
                f"The log and report could not be made from this drive's journal:\n{exc!r}\n\n"
                "The receiver tries again each time it starts (after every update of the app).\n"
                f'By hand: wrangler-obd from-journal "{folder}" --write\n', encoding="utf-8")
        except OSError:
            pass
        return False


def build_waiting(data_dir: Path) -> int:
    """Make the files of every recorder's drive in ``data_dir`` that has none yet: the PC went off
    before it could, or its code could not at the time and has been mended since. Returns how many."""
    done = 0
    try:
        folders = sorted(p for p in Path(data_dir).iterdir() if p.is_dir())
    except OSError:
        return 0
    for folder in folders:
        if (folder / "report.json").exists() or not _read_json(folder / "pi-drive.json", {}).get("recorder"):
            continue
        done += build_or_say_why_not(folder)
    if done:
        logbook.update_all_drives(Path(data_dir))
    return done


def _write_json(path: Path, data) -> None:
    """Write via a temporary file, so a half-written file is never left behind."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def pairing_token(data_dir: Path) -> str:
    """The code shared with the Pi, created the first time it is needed."""
    path = Path(data_dir) / PAIRING_FILE
    token = _read_json(path, {}).get("token")
    if not token:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        token = secrets.token_urlsafe(24)
        _write_json(path, {"token": token})
    return token


STAY_AWAKE_S = 600  #: after a drive arrives, keep a woken PC up this long (for Google Drive and the like)


class KeepAwake:
    """Hold off Windows sleep for a while after a drive arrives.

    When the Pi wakes a sleeping PC with Wake-on-LAN and nobody touches it, Windows goes
    back to sleep after about 2 minutes. That's enough for the upload, but not for a sync
    program such as Google Drive to copy the new drive to the cloud. ``poke()`` asks
    Windows to stay up for ``seconds`` more; afterwards the PC sleeps on its normal schedule.
    Does nothing on other systems.
    """

    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

    def __init__(self, seconds: float = STAY_AWAKE_S, setter=None) -> None:
        self.seconds = seconds
        self.until = 0.0
        self.cond = threading.Condition()
        self.thread: threading.Thread | None = None
        if setter is None and sys.platform == "win32":
            import ctypes
            setter = ctypes.windll.kernel32.SetThreadExecutionState  # type: ignore[attr-defined]
        self.setter = setter  #: None = not Windows, nothing to do

    def poke(self) -> None:
        if self.setter is None or self.seconds <= 0:
            return
        with self.cond:
            self.until = time.monotonic() + self.seconds
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._hold, daemon=True)
                self.thread.start()
            self.cond.notify_all()

    def _hold(self) -> None:
        # The request belongs to the thread that makes it, so one thread holds it and lets it go.
        self.setter(self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED)
        try:
            with self.cond:
                while (left := self.until - time.monotonic()) > 0:
                    self.cond.wait(min(left, 60))
        finally:
            self.setter(self.ES_CONTINUOUS)


class Receiver:
    """Where received drives go, separate from the web server so it can be tested directly."""

    def __init__(self, data_dir: Path, token: str, awake: KeepAwake | None = None, label: str | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.token = token
        self.label = label or drive_label(self.data_dir)  #: drive folders end with this, e.g. "jeep drive"
        self.incoming = self.data_dir / ".incoming"
        self.lock = threading.Lock()
        self.awake = awake or KeepAwake()

    def allowed(self, token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(token.encode(), self.token.encode())

    def put_file(self, drive: str, name: str, data: bytes, digest: str | None) -> None:
        if not sync.DRIVE_ID.match(drive) or not sync.FILE_NAME.match(name):
            raise ValueError("bad drive or file name")
        if digest and hashlib.sha256(data).hexdigest() != digest.lower():
            raise ValueError(f"{name} arrived damaged")
        folder = self.incoming / drive
        self.awake.poke()
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / (name + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, folder / name)

    def finish(self, drive: str, meta: dict) -> str:
        """File a drive once all its files are here and intact. Safe to call again for the same drive."""
        if not sync.DRIVE_ID.match(drive):
            raise ValueError("bad drive name")
        with self.lock:
            index = _read_json(self.data_dir / INDEX_FILE, {})
            if drive in index and (self.data_dir / index[drive]).is_dir():
                # Sent again because the first "it's filed" never reached the Pi: drop the second copy.
                shutil.rmtree(self.incoming / drive, ignore_errors=True)
                return index[drive]
            files = meta.get("files") or {}
            folder = self.incoming / drive
            bad = [n for n, d in files.items()
                   if not sync.FILE_NAME.match(n) or not (folder / n).is_file() or sync.sha256_file(folder / n) != d]
            if bad or not files:
                raise ValueError(f"missing or damaged: {', '.join(bad) or 'everything'}")
            name = self._folder_name(meta)
            target, n = self.data_dir / name, 2
            while target.exists():
                target = self.data_dir / f"{name} {n}"
                n += 1
            for leftover in folder.glob("*.part"):
                leftover.unlink()
            shutil.move(str(folder), str(target))
            info = {k: v for k, v in meta.items() if k != "files"}
            _write_json(target / "pi-drive.json", {**info, "received_at": datetime.now().isoformat(timespec="seconds")})
            index[drive] = target.name
            _write_json(self.data_dir / INDEX_FILE, index)
            self.awake.poke()
        # Beside the answer, so the Pi isn't kept waiting: it may be running on its own battery.
        threading.Thread(target=self._after_arrival, args=(target,), daemon=True).start()
        return target.name

    def _after_arrival(self, folder: Path) -> None:
        """A drive that came as a journal alone (the recorder's) gets its log and report made here."""
        build_or_say_why_not(folder)
        logbook.update_all_drives(self.data_dir)

    def _folder_name(self, meta: dict) -> str:
        try:
            start = datetime.fromtimestamp(float(meta["start_epoch"]))
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            start = datetime.now()
        label = no_start_label(self.label) if meta.get("kind") == sync.NO_START else self.label
        return f"{start:%Y-%m-%d %H%M} {label}"

    def save_status(self, status: dict) -> dict:
        """Keep what the Pi said; return the requests it hasn't carried out yet (the reply to its check-in)."""
        keep = {k: status[k] for k in list(status)[:40] if isinstance(k, str)}
        keep["heard_at"] = time.time()
        _write_json(self.data_dir / STATUS_FILE, keep)
        return settle_requests(self.data_dir, keep)


class OnePortServer(ThreadingHTTPServer):
    """A web server that never shares its port with another program.

    Python asks for address reuse, which on Windows lets two programs listen on the same port,
    with either one getting any given request. The Jeep's and the Trax's app open together need
    a port each, and a second receiver has to fail so it can exit.
    """

    allow_reuse_address = sys.platform != "win32"


class Garage:
    """Every car's ``Receiver``, picked by the pairing code its Pi sends.

    ``cars`` maps a car's key ("jeep", "trax") to its folder. A car is served once
    its folder has a pairing file; one set up later is found the first time a code
    this receiver doesn't know arrives (at most every ``RELOAD_GAP_S``).
    """

    def __init__(self, cars: dict[str, Path], awake: KeepAwake | None = None) -> None:
        self.cars = {key: Path(folder) for key, folder in cars.items()}
        self.awake = awake or KeepAwake()
        self.receivers: dict[str, Receiver] = {}
        self.lock = threading.Lock()
        self.loaded_at = 0.0
        self.busy_at: float | None = None  #: when a drive (or the logger's own update) last moved
        self.load()

    def touch(self) -> None:
        self.busy_at = time.monotonic()

    def quiet_for(self, seconds: float) -> bool:
        """No file of a drive, or of a Pi's own update, in the last ``seconds``. Check-ins don't count:
        a Pi that is on at home sends one every 30 seconds."""
        return self.busy_at is None or time.monotonic() - self.busy_at >= seconds

    def load(self) -> None:
        for key, folder in self.cars.items():
            if key in self.receivers:
                continue  # a pairing code never changes once made
            token = _read_json(folder / PAIRING_FILE, {}).get("token")
            if token:
                v = vehicles.VEHICLES.get(key)
                self.receivers[key] = Receiver(folder, token, self.awake, label=v.drive_label if v else None)
        self.loaded_at = time.monotonic()

    def _match(self, token: str) -> Receiver | None:
        for rec in list(self.receivers.values()):
            if rec.allowed(token):
                return rec
        return None

    def find(self, token: str | None) -> Receiver | None:
        """The receiver of the car with this pairing code, or None."""
        if not token:
            return None
        rec = self._match(token)
        if rec is None and len(self.receivers) < len(self.cars):
            with self.lock:
                if time.monotonic() - self.loaded_at >= RELOAD_GAP_S:
                    self.load()
            rec = self._match(token)
        return rec


class Handler(BaseHTTPRequestHandler):
    garage: Garage
    receiver: Receiver  #: the car whose pairing code this request carries (set by ``_authorised``)
    server_version = "WranglerReceiver"

    def log_message(self, *args) -> None:
        pass

    def _json(self, data, code: int = 200) -> None:
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorised(self) -> bool:
        rec = self.garage.find(self.headers.get(sync.TOKEN_HEADER))
        if rec is not None:
            self.receiver = rec
            return True
        self._json({"error": "wrong pairing code"}, 403)
        return False

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > sync.MAX_FILE_BYTES:
            raise ValueError("too large")
        return self.rfile.read(length)

    def do_GET(self) -> None:
        if not self._authorised():
            return
        path = urlparse(self.path).path
        if path == "/ping":
            return self._json({"ok": True, "name": socket.gethostname(),
                               "launch": os.environ.get(LAUNCH_ENV)})
        if path.startswith("/update/"):
            return self._update(path[len("/update/"):])
        self._json({"error": "unknown"}, 404)

    def _update(self, what: str) -> None:
        """The Pi updating itself from this PC's copy of the logger (``piupdate.py``)."""
        self.garage.touch()
        from . import pisetup  # here, not at the top: pisetup imports this module

        if what == "manifest":
            return self._json(pisetup.update_manifest())
        if what.startswith("file/"):
            data = pisetup.package_file(what[len("file/"):])
            if data is None:
                return self._json({"error": "not one of the logger's files"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header(sync.SHA_HEADER, sync.hashlib.sha256(data).hexdigest())
            self.end_headers()
            self.wfile.write(data)
            return
        self._json({"error": "unknown"}, 404)

    def do_PUT(self) -> None:
        if not self._authorised():
            return
        parts = urlparse(self.path).path.strip("/").split("/")
        try:
            if len(parts) != 3 or parts[0] != "drives":
                return self._json({"error": "unknown"}, 404)
            self.garage.touch()
            self.receiver.put_file(parts[1], parts[2], self._body(), self.headers.get(sync.SHA_HEADER))
            self._json({"ok": True})
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)

    def do_POST(self) -> None:
        if not self._authorised():
            return
        parts = urlparse(self.path).path.strip("/").split("/")
        try:
            body = json.loads(self._body() or b"{}")
            if not isinstance(body, dict):
                raise ValueError("expected an object")
            if parts == ["status"]:
                return self._json({"ok": True, "requests": self.receiver.save_status(body)})
            if len(parts) == 3 and parts[0] == "drives" and parts[2] == "done":
                return self._json({"ok": True, "folder": self.receiver.finish(parts[1], body)})
            self._json({"error": "unknown"}, 404)
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)


def _answer_discovery(sock: socket.socket, http_port: int) -> None:
    while True:
        try:
            data, addr = sock.recvfrom(2048)
        except OSError:
            return
        try:
            if json.loads(data).get("wrangler") != "discover":
                continue
        except (ValueError, AttributeError):
            continue
        reply = {"wrangler": "receiver", "port": http_port, "name": socket.gethostname()}
        try:
            sock.sendto(json.dumps(reply).encode(), addr)
        except OSError:
            pass


def serve(data_dir: Path | None = None, host: str = "0.0.0.0", port: int = sync.HTTP_PORT,
          discovery_port: int | None = sync.DISCOVERY_PORT,
          cars: dict[str, Path] | None = None) -> tuple[ThreadingHTTPServer, socket.socket | None]:
    """Start listening. Raises OSError when another receiver already has the port.

    With nothing given it serves every car in ``vehicles.py`` from its own Documents folder
    (the Jeep's pairing code is made if it has none, as it always was). ``data_dir`` serves
    only the active car, from that folder; ``cars`` names the folders outright.
    """
    if cars is None:
        if data_dir is not None:
            cars = {vehicles.current().key: Path(data_dir)}
        else:
            cars = {key: vehicles.data_dir(key) for key in vehicles.VEHICLES}
            cars = {vehicles.DEFAULT: cars.pop(vehicles.DEFAULT), **cars}
    first = Path(next(iter(cars.values())))
    first.mkdir(parents=True, exist_ok=True)
    pairing_token(first)
    garage = Garage(cars)
    handler = type("BoundReceiverHandler", (Handler,), {"garage": garage})
    server = OnePortServer((host, port), handler)
    for folder in cars.values():  # drives that arrived and never got their files
        threading.Thread(target=build_waiting, args=(Path(folder),), daemon=True).start()
    udp = None
    if discovery_port is not None:
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            udp.bind((host, discovery_port))
        except OSError:
            server.server_close()
            udp.close()
            raise
        threading.Thread(target=_answer_discovery, args=(udp, server.server_address[1]), daemon=True).start()
    return server, udp


def is_running(data_dir: Path | None = None, port: int = sync.HTTP_PORT) -> bool:
    """Whether a receiver that knows this car's pairing code answers on this computer."""
    token = _read_json(Path(data_dir or default_data_dir()) / PAIRING_FILE, {}).get("token")
    if not token:
        return False  # never set up, so it can't be running with our code
    return sync.Uploader(token, port=port)._ping(f"http://127.0.0.1:{port}")


def answering(token: str, port: int = sync.HTTP_PORT) -> dict:
    """What the receiver on this computer says about itself (``/ping``), or {} when none answers."""
    try:
        return sync.Uploader(token, port=port)._request("GET", f"http://127.0.0.1:{port}/ping", timeout=3)
    except sync.ReceiverError:
        return {}


def port_taken(port: int = sync.HTTP_PORT) -> bool:
    """Whether something already listens on the receiver's port on this computer. With
    ``is_running`` False, that's a receiver that doesn't know the car: one started before
    this version, which serves only the Jeep until the PC restarts."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def received_drives(data_dir: Path | None = None, limit: int = 50, label: str | None = None) -> list[dict]:
    """Drives that came from the car's Pi, newest first, with a few numbers for a list."""
    data_dir = Path(data_dir or default_data_dir())
    label = label or drive_label(data_dir)
    out = []
    found = [*data_dir.glob(f"* {label}*"), *data_dir.glob(f"* {no_start_label(label)}*")]
    for folder in sorted(found, reverse=True)[:limit]:
        if not folder.is_dir():
            continue
        meta = _read_json(folder / "pi-drive.json", {})
        doc = _read_json(folder / "report.json", {})
        out.append({
            "folder": folder.name,
            "duration_s": meta.get("duration_s"),
            "end_reason": meta.get("end_reason"),
            "no_start": meta.get("kind") == sync.NO_START,
            "lowest_v": (doc.get("key_on_no_start") or {}).get("lowest_v"),
            "recovered": bool(meta.get("recovered")),
            "mpg": (doc.get("fuel_economy") or {}).get("mpg"),
            "code_changes": len((doc.get("code_checks") or {}).get("changes") or []),
            "check_engine_light_on": doc.get("check_engine_light_on"),
            "has_report": (folder / "report.md").is_file(),
            "drive_notes": logbook.read_notes(folder),
        })
    return out


def requests(data_dir: Path | None = None) -> dict:
    """Requests waiting for the Pi's next check-in."""
    return _read_json(Path(data_dir or default_data_dir()) / REQUESTS_FILE, {})


def request_survey(data_dir: Path | None, arm: bool) -> dict:
    """Ask the Pi to run (or not run) the one-time survey session at its next engine start."""
    path = Path(data_dir or default_data_dir()) / REQUESTS_FILE
    req = {**_read_json(path, {}), "survey": "arm" if arm else "disarm", "survey_asked_at": time.time()}
    _write_json(path, req)
    return req


def settle_requests(data_dir: Path, status: dict) -> dict:
    """Drop the requests the Pi's check-in shows are done; return the rest, to send back to it."""
    path = Path(data_dir) / REQUESTS_FILE
    req = _read_json(path, {})
    want = req.get("survey")
    done = (want == "arm" and (status.get("survey_session_armed") or status.get("survey_mapping_done"))) or \
           (want == "disarm" and not status.get("survey_session_armed"))
    if want and done:
        req = {k: v for k, v in req.items() if not k.startswith("survey")}
        if req:
            _write_json(path, req)
        else:
            path.unlink(missing_ok=True)
    return {k: v for k, v in req.items() if not k.endswith("_at")}


def status(data_dir: Path | None = None) -> dict:
    """What the Pi said the last time it checked in, or {}."""
    return _read_json(Path(data_dir or default_data_dir()) / STATUS_FILE, {})


def main(argv: list[str] | None = None) -> int:
    from . import autoupdate  # here, not at the top: it imports this module

    try:
        server, udp = serve()
    except OSError:
        return 0  # already running
    return autoupdate.Host(server, udp).run()


if __name__ == "__main__":  # last: everything above must exist before the server starts
    sys.exit(main())
