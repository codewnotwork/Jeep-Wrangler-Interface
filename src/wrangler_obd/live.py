"""Live console: send read-only requests to the truck through the Pi, one at a time.

For hands-on exploration while the Jeep idles in the driveway: someone on the
home network (an SSH session from the PC) asks, the truck answers within
seconds, and the next question can depend on the last answer.

On the Pi::

    sudo systemctl start wrangler-live     # pauses the logger, holds the adapter
    python3 -m wrangler_obd.live ask ATSH7E0 2101 2102
    printf 'ATSH7E0\\n2101\\n' | python3 -m wrangler_obd.live ask -
    python3 -m wrangler_obd.live ask "monitor 10"
    sudo systemctl stop wrangler-live      # the logger starts again by itself

The service gives the logger back on its own after 10 minutes without a
request (and after 2 hours in any case), so the Pi is never left without its
logger. Every request and answer is written to ``<data_dir>/live/``.

**During a drive** the logger itself answers on the same socket (``Mailbox``):
``live ask`` works the same, and the questions are slotted in between the
logger's passes (at most about a second per pass), so the drive keeps being
recorded. In a drive only read requests and ``ATSH`` (which module to ask)
are allowed; adapter settings and ``monitor`` wait for a parked session.

Read-only, enforced here and not left to whoever is asking: only services that
read (01-03, 05-07, 09, 0A, 18, 19, 1A, 21, 22, 3E and the request to stay in
the normal "default" session, 10 01 / 10 81) reach the truck. Anything that
writes, clears codes, resets a module, opens a session or asks for security
access is refused before it is sent. Of the adapter's own commands only a short
list is allowed (``_AT_ALLOWED``): the ones that cannot change its stored
settings or the way a request goes out on the bus.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import threading
import time
from collections import deque
from pathlib import Path

SOCKET = "/run/wrangler-live/live.sock"
IDLE_S = 600
MAX_S = 2 * 3600
MONITOR_MAX_S = 60


class Refused(ValueError):
    """A request the live console will not send."""


#: Services that only read. (Mode 04 clears codes, 08 runs tests, 2E/3B write,
#: 2F/30 move actuators, 31 runs routines, 11 resets, 27 unlocks, 14 clears,
#: 28/85 change what modules send, 34-37 download, 23/3D touch memory.)
READ_SERVICES = {0x01, 0x02, 0x03, 0x05, 0x06, 0x07, 0x09, 0x0A, 0x18, 0x19, 0x1A, 0x21, 0x22, 0x3E}
#: Session control only to stay in (or return to) the normal default session.
DEFAULT_SESSION = {"1001", "1081"}

_HEX = re.compile(r"[0-9A-F]+")
#: The adapter commands allowed, and no others. Everything here only chooses who is asked, what is
#: listened to, how replies are shown or how long to wait. Left out on purpose, because with them a
#: harmless looking request turns into something else on the bus: ATCAF0 and the user protocols
#: ATSPA-C (the bytes go out raw, so 0104 is a 1-byte 04: clear codes), ATCEA (puts a byte in front),
#: ATRTR, ATWM and ATFCSD with anything but a flow control frame.
_AT_ALLOWED = re.compile(
    r"AT(?:I|@1|RV|DPN?|Z|D"                             # identify, voltage, protocol in use, reset, defaults
    r"|[ELSH][01]|CAF1|AL|NL"                            # echo, line feeds, spaces, headers, formatting on
    r"|SH(?:[0-9A-F]{3}|[0-9A-F]{6}|[0-9A-F]{8})|CP[0-9A-F]{2}"           # which module to ask
    r"|CRA(?:[0-9A-FXW]{3}|[0-9A-FXW]{8})?|AR|C[FM](?:[0-9A-F]{3}|[0-9A-F]{8})"  # whose replies to show
    r"|FCSH(?:[0-9A-F]{3}|[0-9A-F]{8})|FCSM[012]|FCSD3[012](?:[0-9A-F]{2}){0,4}"  # flow control
    r"|[ST]PA?[0-9]|ST[0-9A-F]{2}|AT[012])")             # protocol (standard ones), waiting time
#: The same for the OBDLink's own (STN) commands: the CAN protocols that frame a request
#: properly (33-36, 53, 54, 63, 64; other numbers can send raw bytes), speed, identify, report.
_ST_ALLOWED = re.compile(r"ST(?:P(?:3[3-6]|5[34]|6[34])|PBR\d{1,7}|PRS|PR|I|DI|VR)")
#: Bytes that fit in one request frame. A longer "request" would be somebody's raw frame.
_MAX_REQUEST = 7


def check(cmd: str) -> str:
    """The command, tidied, if the console may send it. Raises ``Refused`` otherwise."""
    c = cmd.strip().replace(" ", "").upper()
    if not c:
        raise Refused("empty")
    if c.startswith("AT"):
        if _AT_ALLOWED.fullmatch(c):
            return c
        raise Refused(f"{c!r}: adapter command not allowed here" + (" (use: monitor N)" if c == "ATMA" else ""))
    if c.startswith("ST"):
        if _ST_ALLOWED.fullmatch(c):
            return c
        raise Refused(f"{c!r}: only STP33-36/53/54/63/64, STPBR, STPR, STPRS, STI, STDI and STVR are allowed")
    if not _HEX.fullmatch(c) or len(c) < 2:  # fullmatch: a line end inside would start a second command
        raise Refused(f"{c!r}: not a hex request")
    body = c if len(c) % 2 == 0 else c[:-1]  # an odd length ends in the "how many replies" digit
    if len(body) > 2 * _MAX_REQUEST:
        raise Refused(f"{c}: longer than one request ({_MAX_REQUEST} bytes)")
    service = int(body[:2], 16)
    if service == 0x10:
        if body in DEFAULT_SESSION:
            return c
        raise Refused(f"{c}: only the default session (1001 or 1081) is allowed")
    if service not in READ_SERVICES:
        raise Refused(f"{c}: service {service:02X} is not a read-only service")
    return c


# -- the service side (runs as root, holds the adapter) -------------------------------


DRIVE_BUDGET_S = 1.0    #: the most time one pass of the logger gives to live questions
DRIVE_TIMEOUT_S = 2.0   #: the longest one question may wait for its answer during a drive
DRIVE_WAIT_S = 120.0    #: an asker waits this long for a drive to answer before it is told why not
BROADCAST_HEADER = "ATSH7DF"
_ATSH = re.compile(r"ATSH[0-9A-F]{3}")


def check_in_drive(cmd: str) -> str:
    """``check``, and during a drive no adapter commands apart from choosing the module (ATSH)."""
    c = check(cmd)
    if c.startswith(("AT", "ST")) and not _ATSH.fullmatch(c):
        raise Refused("during a drive only ATSH (which module) and read requests are sent; adapter "
                      "settings wait for a parked live session")
    return c


class _Pending:
    def __init__(self, cmds: list[str], timeout: float | None) -> None:
        self.cmds, self.timeout = cmds[:500], timeout
        self.results: list[dict] = []
        self.header: str | None = None   #: the module this request chose, re-chosen if it spans passes
        self.done = threading.Event()


class Mailbox:
    """Live questions while the logger records, answered between its passes.

    A thread takes requests on the live socket and queues them; the logger calls
    ``answer_some`` once per pass. Every request and answer goes in ``log_dir``."""

    def __init__(self, log_dir: Path, path: str = SOCKET, wait_s: float = DRIVE_WAIT_S) -> None:
        self.log_dir, self.path, self.wait_s = Path(log_dir), path, wait_s
        self.queue: deque[_Pending] = deque()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.answered = 0
        self._thread: threading.Thread | None = None

    # -- the socket side --------------------------------------------------------------

    def start(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        if os.path.exists(self.path):
            os.unlink(self.path)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.path)
        os.chmod(self.path, 0o666)
        srv.listen(4)
        srv.settimeout(1.0)
        self._thread = threading.Thread(target=self._serve, args=(srv,), daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.stop.set()
        if self._thread is not None:
            self._thread.join(3)

    def _serve(self, srv: socket.socket) -> None:
        try:
            while not self.stop.is_set():
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                threading.Thread(target=self._one, args=(conn,), daemon=True).start()
        finally:
            srv.close()
            try:
                os.unlink(self.path)
            except OSError:
                pass

    def _one(self, conn: socket.socket) -> None:
        with conn:
            try:
                conn.settimeout(30)
                data = b""
                while not data.endswith(b"\n"):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                request = json.loads(data.decode() or "{}")
                if request.get("stop"):
                    conn.sendall(b'{"note": "the logger answers these during drives; there is no session to stop"}\n')
                    return
                timeout = request.get("timeout")
                p = _Pending([str(c) for c in request.get("cmds", [])],
                             min(float(timeout), DRIVE_TIMEOUT_S) if timeout else DRIVE_TIMEOUT_S)
                with self.lock:
                    self.queue.append(p)
                if not p.done.wait(self.wait_s):
                    with self.lock:
                        if p in self.queue:
                            self.queue.remove(p)
                    p.results.append({"cmd": "", "error": "not answered: no drive is being recorded right now (start "
                                      "the engine, or use a parked live session)"})
                for out in p.results:
                    conn.sendall((json.dumps(out) + "\n").encode())
            except (OSError, ValueError) as exc:
                try:
                    conn.sendall((json.dumps({"error": f"bad request: {exc}"}) + "\n").encode())
                except OSError:
                    pass

    # -- the logger side --------------------------------------------------------------

    def _log(self, entry: dict) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        with open(self.log_dir / time.strftime("%Y-%m-%d.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": round(time.time(), 2), "during_drive": True, **entry}) + "\n")

    def _finish(self, p: _Pending) -> None:
        """Hand the answers over once every question of ``p`` has one."""
        if len(p.results) >= len(p.cmds):
            with self.lock:
                if self.queue and self.queue[0] is p:
                    self.queue.popleft()
            p.done.set()

    def answer_some(self, elm, budget_s: float = DRIVE_BUDGET_S) -> int:
        """Answer queued questions for up to ``budget_s``, then put the adapter back the way the
        logger left it. A request that doesn't fit carries on at the next pass. Returns how many."""
        from .elm327 import ElmError
        from .transport import TransportError

        if not self.queue:
            return 0
        start, n, touched = time.monotonic(), 0, False
        try:
            while time.monotonic() - start < budget_s:
                with self.lock:
                    p = self.queue[0] if self.queue else None
                if p is None:
                    break
                if p.header and len(p.results) < len(p.cmds):
                    elm.command(p.header)
                    touched = True
                first = True  # each pass moves a request on by at least one question
                while len(p.results) < len(p.cmds) and (first or time.monotonic() - start < budget_s):
                    first = False
                    cmd = p.cmds[len(p.results)]
                    try:
                        c = check_in_drive(cmd)
                    except Refused as exc:
                        out = {"cmd": cmd, "refused": str(exc)}
                    else:
                        t0 = time.monotonic()
                        try:
                            reply = elm.command(c, timeout=p.timeout)
                            out = {"cmd": c, "reply": reply, "ms": round((time.monotonic() - t0) * 1000)}
                        except TransportError as exc:
                            # The adapter is gone or stuck. Answered with that, not asked again at
                            # every pass: it may be this question that silenced it.
                            p.results.append({"cmd": c, "error": str(exc)})
                            self._log(p.results[-1])
                            self._finish(p)
                            raise
                        except (ElmError, OSError) as exc:
                            out = {"cmd": c, "error": str(exc)}
                        if c.startswith("ATSH"):
                            p.header, touched = c, True
                    self._log(out)
                    p.results.append(out)
                    n += 1
                self._finish(p)
        finally:
            if touched:
                elm.command(BROADCAST_HEADER)  # the logger's own requests go out as before
        self.answered += n
        return n


class Console:
    def __init__(self, elm, log_path: Path, clock=time.monotonic):
        self.elm, self.log_path, self.clock = elm, log_path, clock
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def _log(self, entry: dict) -> None:
        entry = {"t": round(time.time(), 2), **entry}
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def run_one(self, cmd: str, timeout: float | None = None) -> dict:
        from .elm327 import ElmError
        from .transport import TransportError

        words = cmd.strip().split()
        if words and words[0].lower() == "monitor":
            try:
                seconds = min(float(words[1]) if len(words) > 1 else 5.0, MONITOR_MAX_S)
            except ValueError:
                out = {"cmd": cmd, "refused": "monitor takes a number of seconds"}
            else:
                lines = self.elm.monitor(seconds)
                out = {"cmd": cmd, "frames": lines if lines is not None else [],
                       "note": None if lines is not None else "this connection cannot listen"}
            self._log(out)
            return out
        try:
            c = check(cmd)
        except Refused as exc:
            out = {"cmd": cmd, "refused": str(exc)}
            self._log(out)
            return out
        t0 = self.clock()
        try:
            reply = self.elm.command(c, timeout=timeout)
            out = {"cmd": c, "reply": reply, "ms": round((self.clock() - t0) * 1000)}
        except (ElmError, TransportError, OSError) as exc:
            out = {"cmd": c, "error": str(exc)}
        self._log(out)
        return out

    def handle(self, request: dict) -> list[dict]:
        timeout = request.get("timeout")
        timeout = min(float(timeout), 30.0) if timeout else None
        return [self.run_one(str(c), timeout) for c in request.get("cmds", [])][:5000]


def serve(console: Console, path: str = SOCKET, idle_s: float = IDLE_S, max_s: float = MAX_S,
          ready=lambda: None) -> str:
    """Answer requests on a local socket until idle or out of time. Returns why it stopped."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    if os.path.exists(path):
        os.unlink(path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    os.chmod(path, 0o666)  # the console is local to the Pi; SSH users ask without sudo
    srv.listen(2)
    srv.settimeout(1.0)
    started = last = time.monotonic()
    ready()
    try:
        while True:
            now = time.monotonic()
            if now - last > idle_s:
                return "idle"
            if now - started > max_s:
                return "time limit"
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            with conn:
                conn.settimeout(30)
                data = b""
                try:
                    while not data.endswith(b"\n"):
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        data += chunk
                    request = json.loads(data.decode() or "{}")
                    if request.get("stop"):
                        conn.sendall(b'{"stopping": true}\n')
                        return "asked to stop"
                    for out in console.handle(request):
                        conn.sendall((json.dumps(out) + "\n").encode())
                except (OSError, ValueError) as exc:
                    try:
                        conn.sendall((json.dumps({"error": f"bad request: {exc}"}) + "\n").encode())
                    except OSError:
                        pass
            last = time.monotonic()
    finally:
        srv.close()
        try:
            os.unlink(path)
        except OSError:
            pass


def open_adapter(cfg: dict):
    from . import vehicles
    from .carlogger import find_adapter
    from .elm327 import Elm327, ElmError
    from .transport import SerialTransport, TransportError

    port = cfg.get("port") or "auto"
    if port == "auto":
        port = find_adapter()
        if port is None:
            raise TransportError("the OBDLink is not plugged in")
    elm = Elm327(SerialTransport(port))
    try:
        elm.connect()
        note = f"connected: {elm.version}, {elm.protocol}"
    except ElmError as exc:
        # Engine off or key off: the adapter still works for AT commands.
        elm.command(f"ATSP{vehicles.current().can_protocol}")
        note = f"adapter ready ({elm.version}), but the truck did not answer yet: {exc}"
    return elm, note


# -- the asking side ------------------------------------------------------------------


def ask(cmds: list[str], path: str = SOCKET, timeout: float | None = None) -> list[dict]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(max(60.0, 2.0 * len(cmds)))
    s.connect(path)
    with s:
        s.sendall((json.dumps({"cmds": cmds, "timeout": timeout}) + "\n").encode())
        s.shutdown(socket.SHUT_WR)
        buf = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    return [json.loads(line) for line in buf.decode().splitlines() if line.strip()]


def format_result(out: dict) -> str:
    if "refused" in out:
        return f"{out['cmd']}  REFUSED: {out['refused']}"
    if "error" in out:
        return f"{out.get('cmd', '?')}  ERROR: {out['error']}"
    if "frames" in out:
        return f"{out['cmd']}  {len(out['frames'])} frames\n" + "\n".join(out["frames"])
    return f"{out['cmd']}  ->  " + " | ".join(out.get("reply", "").splitlines())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wrangler-live", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="what", required=True)
    p_serve = sub.add_parser("serve", help="hold the adapter and answer requests (run by wrangler-live.service)")
    p_serve.add_argument("--config", default="/etc/wrangler-logger.json")
    p_ask = sub.add_parser("ask", help="send requests; '-' reads them from standard input, one per line")
    p_ask.add_argument("cmds", nargs="+")
    p_ask.add_argument("--timeout", type=float, help="seconds to wait for each answer")
    p_ask.add_argument("--json", action="store_true", help="print the raw results")
    sub.add_parser("stop", help="end the session (the logger starts again)")
    args = parser.parse_args(argv)

    if args.what == "serve":
        from .carlogger import load_config

        cfg = load_config(args.config)
        elm, note = open_adapter(cfg)
        log_path = Path(cfg.get("data_dir") or "/var/lib/wrangler") / "live" / time.strftime("%Y-%m-%d %H%M%S.jsonl")
        console = Console(elm, log_path)
        console._log({"note": note})
        print(note, flush=True)
        try:
            why = serve(console)
        finally:
            elm.close()
        console._log({"note": f"session ended: {why}"})
        print(f"session ended: {why}", flush=True)
        return 0

    if not os.path.exists(SOCKET):
        print("No live session. Start one with: sudo systemctl start wrangler-live", file=sys.stderr)
        return 2
    if args.what == "stop":
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(SOCKET)
        with s:
            s.sendall(b'{"stop": true}\n')
            print(s.recv(1024).decode().strip())
        return 0
    cmds = args.cmds
    if cmds == ["-"]:
        cmds = [ln.strip() for ln in sys.stdin if ln.strip() and not ln.lstrip().startswith("#")]
    for out in ask(cmds, timeout=args.timeout):
        print(json.dumps(out) if args.json else format_result(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
