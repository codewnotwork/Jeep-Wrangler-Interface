"""The in-Jeep logger: runs on a Raspberry Pi and records every drive by itself.

It starts when the Pi boots (the Pi powers up with the ignition), waits for
the OBDLink adapter and the truck, and records the drive with the same
``Monitor`` the app's dashboard uses, so each drive gets the same log.csv,
report.md and report.json. When the engine has been off for a little while,
or the truck stops answering, the drive is finished.

A drive starts at key on, before the engine runs, so the battery check
(resting voltage, the dip while cranking, how long it cranked) is part of
the drive. The green light says when it is safe to crank: solid while the
logger reads codes and readiness, blink code 13 once it is watching the
voltage, the usual heartbeat once the engine runs. If the dip while cranking
makes the adapter stop answering, the recording carries on through it (up to
``crank_ride_through_s``), and so does a drive when an answer is garbled or
missing (up to ``drive_ride_through_s``). Key on without a start (no voltage dip, engine never
running) is not kept.

Whenever home WiFi is in range, finished drives are sent to the drive
receiver on the PC (see ``sync.py``), and kept on the Pi until they are.

Power and the SD card:

* With a power board (LiFePO4wered/Pi+ by default), the Pi keeps running on
  the board's battery after the key is turned off. The logger notices the
  outside power is gone, finishes the drive, gives the upload a couple of
  minutes, then shuts the Pi down properly. If power comes back first (a
  quick stop, or the dip while cranking), it carries on.
* Without one, a power cut is still survivable: the log is forced onto the
  card every few seconds, each drive lives in its own folder, and a drive
  that was cut off is finished from its log at the next start.

Run it with ``python3 -m wrangler_obd.carlogger --config /etc/wrangler-logger.json``.
``--sim`` uses the simulator instead of the truck, for trying it at a desk.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import threading
import time
from datetime import datetime, timezone
from glob import glob
from pathlib import Path
from typing import Callable

from . import (__version__, battery, checks, drives, durable, economy, health, itemwatch, journal as journal_mod, pidsearch,
               report, scan as scan_mod, survey as survey_mod, sync, vehicles)
from . import cars, recorder  # at the top, so a copy of the logger that lacks them is not installed
from .elm327 import Elm327, ElmError
from .monitor import ITEM_DROPS_MAX, SELF_TEST_S, SELF_TESTS_FILE, VOLTAGE_FILE, Monitor
from .piupdate import GOOD_AFTER_S
from .transport import SerialTransport, TransportError

log = logging.getLogger("wrangler-logger")

KEY_OFF_POWER = "key off (power went off)"
#: The adapter stopped answering during the crank and did not come back in ``crank_ride_through_s``.
CRANK_LOST = "lost contact during the crank"
NOT_STARTED = "key on, but the engine was not started"
KEY_OFF_QUIET = "key off (truck went quiet)"
#: A recorder's recording that ended only because its journal was full: the drive goes on in the next one.
CARRIED_ON = "carried on in the next recording (the journal reached its size limit)"
#: Up to this last speed (a second or two old) a truck can have been rolling to a stop: about 9 mph.
KEY_OFF_MAX_KMH = 15.0
SURVEY_ARMED = "session.armed"

DEFAULTS: dict = {
    #: Vehicle profile (see vehicles.py): "jeep" or "trax". Sets the report name, the
    #: transmission computer's address and which manufacturer readings are tried.
    "vehicle": "jeep",
    "data_dir": "/var/lib/wrangler",
    "port": "auto",              #: serial device of the OBDLink, or "auto"
    "power": "none",             #: "lifepo4wered", "gpio:<pin>" (low = power lost) or "none"
    "token": "",                 #: pairing code from the PC
    "pc_hosts": [],              #: PC addresses to try before broadcasting
    #: Network card address (MAC) of a PC that sleeps between drives. When drives are waiting
    #: and no receiver answers, the Pi wakes that PC with Wake-on-LAN and waits for it.
    "wake_mac": "",
    "wake_wait_s": 90,           #: how long to keep trying after a wake-up before giving up
    "wake_every_s": 300,         #: at most one wake-up this often
    "receiver_port": sync.HTTP_PORT,
    "discovery_port": sync.DISCOVERY_PORT,
    "speed_factor": 1.0,         #: tire size correction, from the app's settings
    "tires": None,
    "engine_on_rpm": 300,
    #: Start the drive at key on (engine off) to catch the battery dip while cranking.
    "crank_capture": True,
    "crank_wait_s": 600,         #: key on this long without a start ends the recording
    "no_start_min_s": 10,        #: key on without a start, shorter than this and without a voltage dip: not kept
    "crank_ride_through_s": 15,  #: no answer from the adapter this long while cranking ends the recording
    "drive_ride_through_s": 10,  #: the same with the engine running: a shorter gap is not the end of the drive
    "engine_off_s": 20,          #: engine off this long ends the drive
    "min_drive_s": 60,           #: shorter drives (moving the truck) are kept only with a crank reading
    "sync_every_s": 5,           #: how often the log is forced onto the card
    "upload_every_s": 30,
    #: Outside power gone this long counts as key off. Long enough that a quick stop (fuel,
    #: a store) keeps the Pi running, so it doesn't shut down and boot again in between.
    "power_off_confirm_s": 180,
    #: When the truck stops answering, how a drive's end is told apart from a real fault.
    #: On a JK the OBD port keeps its 12 V after key off until a door opens, so the bus
    #: goes quiet first and the power board only sees the power go a little later.
    "key_off_power_wait_s": 5,   #: wait this long for the power to go (power board only)
    "key_off_probe_s": 10,       #: then ask for rpm and speed for this long
    "key_off_probe_every_s": 2,
    "idle_max_rpm": 1200,        #: at or below this, with speed 0, the truck counts as idling
    "grace_s": 300,              #: time on battery for saving and uploading, after key off is confirmed
    #: Power board backstop: the board cuts the power by itself this long after outside power
    #: goes. Must cover power_off_confirm_s + grace_s with room to spare.
    "auto_shutdown_min": 15,
    "keep_sent": 300,            #: drives kept on the Pi after they reached the PC
    "min_free_mb": 500,
    "retry_s": 10,
    "led": True,
    #: Spend the next drive hunting for transmission temperature instead of logging it:
    #: repeated scans of the manufacturer data items, cold at the start and warmer later.
    #: Runs once; the file "trans-hunt.done" in data_dir records that it ran (delete it to repeat).
    "trans_hunt": False,
    #: Spend drives on a full survey of every module and data item instead of the
    #: normal log, until it finishes (several drives). Progress lives in
    #: data_dir/survey/state.json; delete that folder to start over.
    #: Off since 2026-12-15: drives are normal logs. To finish the mapping, park, arm a
    #: one-time session (``sudo systemctl start wrangler-survey-once`` on the Pi) and
    #: start the engine: the survey runs while the truck sits still and stops when the
    #: mapping is done or the truck moves. Then normal logging carries on.
    "survey": False,
    "survey_listen_s": 30,
    #: On normal drives, read a few of the hidden data items the survey found on every pass
    #: (items.csv in the drive's folder), so the PC can work out what they are (decoder.py).
    #: Does nothing until the survey has found some items. See itemwatch.py.
    "item_watch": True,
    "item_watch_per_pass": 10,
    #: Ask the car for every published PID, a few per pass, until all have been tried (pidsearch.py).
    #: Only the Trax has a list; does nothing in the Jeep.
    "pid_search": True,
    #: Answer live questions from the PC during drives, between passes (``live.Mailbox``).
    "live_in_drive": True,
    #: Update the logger from the PC's copy when home, idle and every drive is sent (``piupdate.py``).
    "auto_update": True,
    "update_every_s": 300,
    "item_watch_modules": [],    #: request addresses to read, e.g. ["7E0"]; empty means every module found
    #: Keep every request to the adapter and its reply as they were, in the drive's folder
    #: (journal.jsonl.gz), so the PC can work the drive out again from them. See journal.py.
    "journal": True,
    #: "new": the recorder (``recorder.py``) keeps the journal and the PC makes the drive's files;
    #: the logger below takes over by itself if the recorder's own code fails twice. "old": the logger.
    "recorder": "new",
    "journal_max_mb": 64,        #: per drive
    "trans_hunt_ranges": [["trans", "21", "00", "FF"], ["trans", "22", "0400", "04FF"],
                          ["engine", "21", "00", "FF"]],
}


CONFIG_COPY = "settings-last-good.json"  #: in the data folder: the settings as they last read well


def _read_config(path: Path) -> dict:
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or not doc:
        raise ValueError("no settings in it")
    return doc


def load_config(path: str | Path | None, copy_dir: str | Path | None = None) -> dict:
    """The defaults with the settings file on top.

    A damaged or empty settings file (a power cut, a bad card) must not stop the logger: a copy of
    the last good one is kept in the data folder and used instead. ``settings_problem`` then says so."""
    cfg = dict(DEFAULTS)
    if not path:
        return cfg
    copy = Path(copy_dir or DEFAULTS["data_dir"]) / CONFIG_COPY
    try:
        doc = _read_config(Path(path))
    except FileNotFoundError:
        log.warning("no config at %s, using defaults", path)
        return cfg
    except (OSError, ValueError) as exc:
        cfg["settings_problem"] = f"{path} is damaged ({exc}); "
        try:
            cfg.update(_read_config(copy))
            cfg["settings_problem"] += "using the copy of the last good settings"
        except (OSError, ValueError):
            cfg["settings_problem"] += "no copy either, using the defaults. Run Install on Pi"
        log.warning("%s", cfg["settings_problem"])
        return cfg
    cfg.update(doc)
    try:
        if copy.parent.is_dir() and (not copy.exists() or copy.read_text(encoding="utf-8") != json.dumps(doc)):
            _write_durable(copy, json.dumps(doc), mode=0o600)  # it holds the pairing code
    except (OSError, ValueError) as exc:
        log.warning("no copy of the settings kept: %r", exc)
    return cfg


# -- power ------------------------------------------------------------------------


def _run(cmd: list[str], timeout: float = 5.0) -> str | None:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


MIN_PLAUSIBLE_TIME = 1_765_000_000  #: Dec 2025: a clock reading earlier than this was never set
POWER_UNKNOWN_S = 30                #: the board not answering this long: the power may have been back unseen
POWER_OFF_AGAIN_S = 60              #: still running this long after asking for the shutdown: ask again
CLOCK_TRUST_GAP_S = 60              #: the board's clock must be this far ahead before it replaces the Pi's


class NoPowerBoard:
    """Nothing to ask: the Pi just loses power with the key."""

    name = "none"

    def rtc_time(self) -> int | None:
        return None

    def set_rtc_time(self, epoch: int) -> bool:
        return False

    def setup(self, cfg: dict) -> None:
        pass

    def external(self) -> bool | None:
        return None

    def details(self) -> dict:
        return {}


class LiFePO4wered:
    """The LiFePO4wered/Pi+ board, through its ``lifepo4wered-cli`` tool."""

    name = "lifepo4wered"
    #: AUTO_BOOT_VIN: the Pi starts whenever outside power appears.
    AUTO_BOOT_VIN = 3

    def __init__(self, cli: str = "lifepo4wered-cli", vin_present_mv: int = 4500) -> None:
        self.cli, self.vin_present_mv = cli, vin_present_mv

    def _get(self, var: str) -> int | None:
        out = _run([self.cli, "get", var])
        m = re.search(r"-?\d+", out or "")
        value = int(m.group()) if m else None
        return value if value is not None and value >= 0 else None

    def setup(self, cfg: dict) -> None:
        # Kept in the board's memory (not its flash) on purpose: removing the
        # battery for a few minutes undoes them if anything ever goes wrong.
        _run([self.cli, "set", "auto_boot", str(self.AUTO_BOOT_VIN)])
        minutes = int(cfg.get("auto_shutdown_min") or 0)
        if minutes > 0:
            _run([self.cli, "set", "auto_shdn_time", str(minutes)])

    def external(self) -> bool | None:
        vin = self._get("vin")
        return None if vin is None else vin >= self.vin_present_mv

    def details(self) -> dict:
        return {"board_battery_mv": self._get("vbat"), "board_input_mv": self._get("vin")}

    def rtc_time(self) -> int | None:
        """The board's own clock (unix time), on board versions that have one; None otherwise."""
        value = self._get("rtc_time")
        return value if value is not None and value >= MIN_PLAUSIBLE_TIME else None

    def set_rtc_time(self, epoch: int) -> bool:
        return _run([self.cli, "set", "rtc_time", str(int(epoch))]) is not None


class GpioPowerSignal:
    """A board that pulls a GPIO pin low when outside power is lost (many supercapacitor boards)."""

    def __init__(self, pin: int) -> None:
        self.pin = pin
        self.name = f"gpio:{pin}"

    def setup(self, cfg: dict) -> None:
        _run(["pinctrl", "set", str(self.pin), "ip", "pu"])

    def external(self) -> bool | None:
        out = _run(["pinctrl", "get", str(self.pin)]) or ""
        if "| hi" in out:
            return True
        if "| lo" in out:
            return False
        return None

    def details(self) -> dict:
        return {}

    def rtc_time(self) -> int | None:
        return None

    def set_rtc_time(self, epoch: int) -> bool:
        return False


def power_board(spec: str):
    spec = (spec or "none").strip().lower()
    if spec == "lifepo4wered":
        return LiFePO4wered()
    if spec.startswith("gpio:"):
        return GpioPowerSignal(int(spec.split(":", 1)[1]))
    return NoPowerBoard()


# -- the drives on the card -------------------------------------------------------


_write_durable = durable.write_text


def read_log(path: Path) -> list[tuple[float, dict[str, float]]]:
    """Samples back from a log.csv, skipping a last line cut off by a power loss."""
    samples = []
    try:
        fh = open(path, newline="", encoding="utf-8", errors="replace")
    except OSError:
        return samples
    with fh:
        rows = battery.csv_rows(fh)
        header = next(rows, None)
        if not header or len(header) < 2:
            return samples
        keys = [h.rsplit(" (", 1)[0] for h in header[2:]]
        for row in rows:
            if len(row) != len(header):
                continue
            try:
                t = float(row[1])
                values = {k: float(v) for k, v in zip(keys, row[2:]) if v != ""}
            except ValueError:
                continue
            samples.append((t, values))
    return samples


def _survey_or_hunt(partial: Path) -> dict | None:
    """What a survey or transmission hunt cut off by a power loss left behind: its kind and length.

    None for a normal recording. The report is written here if there is none yet."""
    passes = []
    for path in sorted(partial.glob("hunt-pass-*.json")):
        try:
            passes.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            continue
    if passes:
        summary = hunt_summary(passes)
        _write_durable(partial / "hunt-summary.json", json.dumps(summary, indent=2))
        _write_durable(partial / "report.md", hunt_markdown(summary, "the power was cut"))
        return {"kind": "transmission temperature hunt", "passes": len(passes),
                "duration_s": float(passes[-1].get("ended_s") or 0)}
    context = partial / survey_mod.CONTEXT_FILE
    if not context.is_file():
        return None
    times = []
    with open(context, newline="", encoding="utf-8", errors="replace") as fh:
        for row in battery.csv_rows(fh):
            try:
                times.append(float(row[0]))
            except (ValueError, IndexError):
                continue
    if len(times) < 2:
        return None  # it had barely begun: nothing to keep
    if not (partial / "report.md").is_file():
        _write_durable(partial / "report.md", "# Full data survey\n\nThe power was cut before this part of the "
                       "survey was saved. What it found is kept with the survey's progress on the Pi, and the next "
                       "survey report includes it.\n")
    return {"kind": "full data survey", "duration_s": times[-1] - times[0]}


def _add_end_reason(folder: Path, reason: str) -> None:
    """Put why a key on without a start ended into its report (known only after the monitor saved it)."""
    try:
        doc = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        doc["key_on_no_start"]["end_reason"] = reason
        text = report.to_markdown(doc)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("end reason not added to the report: %r", exc)
        return
    _write_durable(folder / "report.json", report.to_json(doc))
    _write_durable(folder / "report.md", text)


def _engine_did_start(folder: Path) -> None:
    """The engine turned out to be running: take the "key on, no start" part out of a saved report."""
    try:
        doc = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        if doc.pop("key_on_no_start", None) is None:
            return
        text = report.to_markdown(doc)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        log.warning("report not corrected: %r", exc)
        return
    _write_durable(folder / "report.json", report.to_json(doc))
    _write_durable(folder / "report.md", text)


class _Either:
    """Set when any of several events is: the recorder stops for the first of them."""

    def __init__(self, *events: threading.Event) -> None:
        self.events = events

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.events)

    def wait(self, seconds: float) -> None:
        self.events[0].wait(seconds)


class _Stopwatch:
    """When a recording began and ended, right even when the Pi's clock is corrected during it.

    The length comes from the monotonic clock. The start is counted back from the end, because
    after a correction the later time is the one to trust."""

    def __init__(self) -> None:
        self.wall, self.t0 = time.time(), time.monotonic()

    def epochs(self) -> dict:
        end, length = time.time(), time.monotonic() - self.t0
        out = {"start_epoch": end - length, "end_epoch": end}
        stepped = end - length - self.wall
        if abs(stepped) >= 2:
            out["clock_corrected_s"] = round(stepped, 1)  # log.csv's timestamps jump by this much
        return out


def read_self_tests(path: Path) -> list[dict]:
    """``self-tests.jsonl`` back into its readings; a line cut short by a power loss is left out."""
    out = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    return out


class DriveStore:
    """One folder per drive under ``root``: ``<id>.partial`` while recording, then ``<id>``.

    A file named ``.sent`` in a finished drive records that the PC has it.
    """

    SENT = ".sent"
    DAMAGED = ".damaged"  #: ends the name of a leftover that could not be finished

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def new(self, now: float | None = None) -> tuple[str, Path]:
        stamp = datetime.fromtimestamp(now or time.time()).strftime("%Y%m%d-%H%M%S")
        host = re.sub(r"[^A-Za-z0-9-]", "", socket.gethostname())[:30] or "pi"
        # The ending keeps two drives apart when the clock repeats itself (a power cut before the
        # time was saved): the PC would take the second one for a drive it already has.
        drive_id = f"{host}-{stamp}-{secrets.token_hex(3)}"
        path = self.root / f"{drive_id}.partial"
        path.mkdir(parents=True, exist_ok=True)
        return drive_id, path

    def finish(self, partial: Path, meta: dict) -> Path:
        drive_id = partial.name[: -len(".partial")]
        final = partial.with_name(drive_id)
        while final.exists():
            final = partial.with_name(f"{drive_id}-{secrets.token_hex(3)}")
        if final.name != drive_id:
            meta = {**meta, "drive_id": final.name}
        durable.sync_files(partial)
        _write_durable(partial / "meta.json", json.dumps(meta, indent=2))
        os.replace(partial, final)
        durable.sync_dir(self.root)
        return final

    def discard(self, path: Path) -> None:
        shutil.rmtree(path, ignore_errors=True)

    def finished(self) -> list[Path]:
        return sorted(p for p in self.root.iterdir() if p.is_dir() and not p.name.endswith((".partial", self.DAMAGED))
                      and (p / "meta.json").is_file())

    def pending(self) -> list[Path]:
        return [p for p in self.finished() if not (p / self.SENT).exists()]

    def meta(self, path: Path) -> dict:
        try:
            return json.loads((path / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"drive_id": path.name}

    def mark_sent(self, path: Path, pc_folder: str) -> None:
        _write_durable(path / self.SENT, json.dumps({"pc_folder": pc_folder, "at": time.time()}))

    def recover(self, notes: str = "", speed_factor: float = 1.0) -> list[Path]:
        """Finish drives that were cut off by a power loss, from what reached the card.

        Each one on its own: a leftover that can't be finished must not keep the logger from
        starting. One that can't be written now (card full or read-only) is left for the next
        start; one that is damaged beyond reading is set aside as ``<id>.damaged``."""
        recovered = []
        for partial in sorted(self.root.glob("*.partial")):
            try:
                done = self._recover_one(partial, notes, speed_factor)
            except OSError as exc:
                log.warning("could not finish %s now, trying again at the next start: %r", partial.name, exc)
            except Exception as exc:
                log.warning("%s is damaged and set aside: %r", partial.name, exc)
                self._set_aside(partial)
            else:
                if done is not None:
                    recovered.append(done)
        return recovered

    def _set_aside(self, partial: Path) -> None:
        name = partial.name[: -len(".partial")]
        target, n = self.root / f"{name}{self.DAMAGED}", 2
        while target.exists():
            target, n = self.root / f"{name}-{n}{self.DAMAGED}", n + 1
        try:
            os.replace(partial, target)
        except OSError as exc:
            log.warning("could not set %s aside: %r", partial.name, exc)

    def set_aside(self) -> list[str]:
        return sorted(p.name for p in self.root.glob(f"*{self.DAMAGED}"))

    def _recover_one(self, partial: Path, notes: str, speed_factor: float) -> Path | None:
        # When it was cut off, before anything is written here.
        ended = max((p.stat().st_mtime for p in partial.iterdir()), default=partial.stat().st_mtime)
        for leftover in partial.glob("*.tmp"):
            leftover.unlink()  # a file that was being written when the power went
        other = _survey_or_hunt(partial)
        if other is not None:
            return self._finish_recovered(partial, other, other.pop("duration_s"), 0, ended)
        kept = journal_mod.find(partial)
        if kept is not None and not (partial / "log.csv").exists():
            # The recorder's: the journal is the drive, and the PC makes the rest from it.
            held = recorder.what_a_journal_holds(kept)
            if held["lines"] < 20:
                self.discard(partial)
                return None
            journal_mod.pack(partial)
            extra = {"recorder": recorder.VERSION, "engine_started": held["engine_ran"],
                     "journal": {"lines": held["lines"], "bytes": None, "error": "cut off by a power loss",
                                 "file": journal_mod.find(partial).name}}
            if not held["engine_ran"]:
                extra["kind"] = sync.NO_START
            return self._finish_recovered(partial, extra, held["seconds"], 0, ended)
        samples = read_log(partial / "log.csv")
        trace = battery.read_trace(partial / VOLTAGE_FILE)
        no_start = None
        if trace and not any(v.get("rpm", 0) >= battery.RUNNING_RPM for _, v in samples):
            no_start = battery.no_start(trace)  # power cut with the key on, before any start
        if len(samples) < 2 and not (no_start and no_start["dips"]):
            self.discard(partial)
            return None
        duration = samples[-1][0] - samples[0][0] if len(samples) > 1 else no_start["seconds"]
        try:
            self._recover_report(partial, samples, trace, no_start, duration, notes, speed_factor)
        except OSError:
            raise
        except Exception as exc:  # the log itself is still worth keeping
            log.warning("could not build a report for %s: %r", partial.name, exc)
        return self._finish_recovered(partial, {"kind": sync.NO_START} if no_start else {}, duration, len(samples),
                                      ended)

    def _recover_report(self, partial: Path, samples: list, trace: list, no_start: dict | None, duration: float,
                        notes: str, speed_factor: float) -> None:
        """The report from the log, unless a whole one was saved before the power went."""
        doc = None
        try:
            doc = json.loads((partial / "report.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if not isinstance(doc, dict) or not doc:
            summary = report.summarize_log(samples, duration)
            doc = report.offline_report(summary, "log.csv", notes=notes,
                                        fuel_economy=economy.summarize(samples, speed_factor))
            doc["recovered_after_power_loss"] = True
            doc["drive"] = drives.drive_summary(samples, speed_factor)
            doc["cranking"] = battery.crank_from_trace(trace)
            doc["drive"]["cranking_min_v"] = (doc["cranking"] or {}).get("cranking_min_v")
            checks.add_to_report(doc, samples, speed_factor)
            tests = read_self_tests(partial / SELF_TESTS_FILE)
            if tests:
                report.add_self_tests(doc, tests, SELF_TEST_S)
            if no_start:
                doc["key_on_no_start"] = no_start
            _write_durable(partial / "report.json", report.to_json(doc))
        elif (partial / "report.md").is_file() and (partial / "report.md").stat().st_size:
            return
        _write_durable(partial / "report.md", report.to_markdown(doc))

    def _finish_recovered(self, partial: Path, extra: dict, duration: float, samples: int, ended: float) -> Path:
        start = _start_epoch(partial / "log.csv") or ended - duration
        meta = {"drive_id": partial.name[: -len(".partial")], "start_epoch": start, "end_epoch": start + duration,
                "duration_s": round(duration, 1), "samples": samples,
                "end_reason": "power was cut before the drive was saved", "recovered": True,
                "logger_version": __version__, "pi": socket.gethostname(), "pi_health": health.summary(partial),
                **extra}
        return self.finish(partial, meta)

    def prune(self, keep_sent: int, min_free_mb: int) -> None:
        sent = [p for p in self.finished() if (p / self.SENT).exists()]
        while sent and (len(sent) > keep_sent or _free_mb(self.root) < min_free_mb):
            self.discard(sent.pop(0))


def _free_mb(path: Path) -> float:
    try:
        return shutil.disk_usage(path).free / 1e6
    except OSError:
        return float("inf")


def _start_epoch(path: Path) -> float | None:
    """The wall clock time of the first sample in a log.csv, counted back from the last one: if the
    clock was corrected in between, the later timestamps are the right ones."""
    first = last = None
    try:
        with open(path, newline="", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.endswith(("\n", "\r")):
                    break  # cut short by a power loss: even its time can be half a number
                try:
                    stamp, elapsed = line.split(",", 2)[:2]
                    last = (datetime.fromisoformat(stamp).timestamp(), float(elapsed))
                except ValueError:
                    continue  # the header, or a line cut short by a power loss
                first = first or last
    except OSError:
        return None
    return last[0] - (last[1] - first[1]) if last else None


def _rolled_back(state_dir: Path) -> dict:
    from . import piupdate

    return piupdate.last_rollback(state_dir)


def installed_build() -> dict:
    """The build the PC's installer put here (``build.json`` beside this file), or {}."""
    try:
        return json.loads((Path(__file__).with_name("build.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _set_system_time(epoch: int) -> bool:
    return _run(["date", "-s", f"@{int(epoch)}"]) is not None


def clock_synced() -> bool | None:
    out = _run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"])
    return None if out is None else out.strip() == "yes"


def find_adapter() -> str | None:
    """The OBDLink's serial device. The EX is an FTDI USB serial adapter."""
    by_id = sorted(glob("/dev/serial/by-id/*"))
    preferred = [p for p in by_id if re.search(r"obd|ftdi|stn|elm", p, re.I)]
    for path in preferred + by_id + sorted(glob("/dev/ttyUSB*")) + sorted(glob("/dev/ttyACM*")):
        if os.path.exists(path):
            return path
    return None


# -- transmission temperature hunt results --------------------------------------------


def hunt_summary(passes: list[dict]) -> dict:
    """Which single bytes changed between passes, rising ones first (the likely temperatures)."""
    context = [{"pass": p["pass"], "started_s": p["started_s"],
                **next(iter(p["scans"].values()), {}).get("engine_readings_at_start", {})} for p in passes]
    rows = []
    for key in passes[0]["scans"]:
        series: dict[str, list[str | None]] = {}
        for i, p in enumerate(passes):
            for item, value in p["scans"].get(key, {}).get("items", {}).items():
                series.setdefault(item, [None] * len(passes))[i] = value
        for item, values in sorted(series.items()):
            present = [v for v in values if v is not None]
            if len(present) < 2 or len(set(present)) == 1:
                continue
            width = min(len(v) for v in present) // 2
            for b in range(width):
                nums = [int(v[2 * b: 2 * b + 2], 16) if v is not None else None for v in values]
                got = [x for x in nums if x is not None]
                if len(set(got)) < 2:
                    continue
                rise = got[-1] - got[0]
                steady = all(y >= x for x, y in zip(got, got[1:]))
                rows.append({
                    "module": key.split("-")[0], "item": item, "byte": b, "values": nums, "rise": rise,
                    "steady_rise": steady and rise > 0,
                    "if_minus_40_F": [None if x is None else round((x - 40) * 9 / 5 + 32) for x in nums],
                    "if_minus_50_F": [None if x is None else round((x - 50) * 9 / 5 + 32) for x in nums],
                })
    rows.sort(key=lambda r: (not r["steady_rise"], -r["rise"]))
    return {"schema": "wrangler-trans-hunt/1", "passes": len(passes), "engine_readings": context,
            "changed_bytes": rows}


def hunt_markdown(summary: dict, reason: str | None) -> str:
    lines = ["# Transmission temperature hunt", "",
             "No normal log for this drive: the logger asked the truck for every manufacturer item",
             f"in its list, {summary['passes']} time(s), from cold to warm. Ended: {reason}.", "",
             "## Engine readings at each pass", "", "| Pass | Minutes in | Coolant °F | Intake air °F |",
             "|---|---|---|---|"]
    for c in summary["engine_readings"]:
        def f(key):
            v = c.get(key)
            return "" if v is None else f"{v * 9 / 5 + 32:.0f}"
        lines.append(f"| {c['pass']} | {c['started_s'] / 60:.1f} | {f('coolant_temp')} | {f('intake_temp')} |")
    lines += ["", "## Bytes that changed (steady risers first)", "",
              "Values are raw bytes per pass. The °F columns show what the bytes would mean if the",
              "item were a temperature stored as value minus 40 or minus 50 °C.", "",
              "| Module | Item | Byte | Raw per pass | As −40 °C, in °F | As −50 °C, in °F | Steady rise |",
              "|---|---|---|---|---|---|---|"]
    for r in summary["changed_bytes"][:60]:
        raw = " → ".join("-" if v is None else str(v) for v in r["values"])
        a = " → ".join("-" if v is None else str(v) for v in r["if_minus_40_F"])
        b = " → ".join("-" if v is None else str(v) for v in r["if_minus_50_F"])
        lines.append(f"| {r['module']} | {r['item']} | {r['byte']} | {raw} | {a} | {b} | "
                     f"{'yes' if r['steady_rise'] else ''} |")
    if not summary["changed_bytes"]:
        lines.append("| | nothing changed between passes | | | | | |")
    return "\n".join(lines) + "\n"


# -- the status light -------------------------------------------------------------


class Led:
    """The Pi's green activity light says what the logger is doing.

    * ``solid``: key on, reading codes and readiness. Wait before cranking.
    * ``ready``: blink code 13, watching the voltage. Ready to crank. One long blink (1 s),
      a 1 s pause, three blinks of 0.5 s on and 0.5 s off (3 s in all), a 2 s pause, then again.
    * ``heartbeat``: recording a drive (engine running).
    * ``off``: back to the Pi's own use (SD card activity flicker).
    """

    #: Blink code 13 as (light on, milliseconds), repeated: 7 s a round. The last off is the
    #: third blink's 0.5 s off plus the 2 s pause.
    CODE_13 = ((True, 1000), (False, 1000),
               (True, 500), (False, 500), (True, 500), (False, 500), (True, 500), (False, 2500))

    def __init__(self, enabled: bool, root: str = "/sys/class/leds") -> None:
        paths = [p for p in (f"{root}/ACT", f"{root}/led0") if os.path.isdir(p)]
        self.path = Path(paths[0]) / "trigger" if enabled and paths else None
        self.default = None
        self.mode: str | None = None
        self._blink_stop = threading.Event()
        self._blinker: threading.Thread | None = None
        if self.path:
            try:
                m = re.search(r"\[([^\]]+)\]", self.path.read_text())
                self.default = m.group(1) if m else None
            except OSError:
                self.path = None

    def recording(self, on: bool) -> None:
        self.show("heartbeat" if on else "off")

    def show(self, mode: str) -> None:
        if mode == "fast":
            mode = "ready"  # the old name
        if not self.path or self.mode == mode:
            return
        self.mode = mode
        self._stop_blinking()  # before the trigger changes: a late brightness write would undo it
        try:
            if mode == "solid":
                self.path.write_text("default-on")
            elif mode == "ready":
                self.path.write_text("none")
                self._blink_stop = threading.Event()
                self._blinker = threading.Thread(target=self._blink, args=(self.CODE_13, self._blink_stop),
                                                 daemon=True)
                self._blinker.start()
            elif mode == "heartbeat":
                self.path.write_text("heartbeat")
            else:
                self.path.write_text(self.default or "mmc0")
        except OSError:
            pass

    def _stop_blinking(self) -> None:
        if self._blinker is not None:
            self._blink_stop.set()
            self._blinker.join(2)
            self._blinker = None

    def _blink(self, code, stop: threading.Event) -> None:
        bright = self.path.parent / "brightness"
        try:
            on = (self.path.parent / "max_brightness").read_text().strip() or "1"
        except OSError:
            on = "1"
        while not stop.is_set():
            for lit, ms in code:
                try:
                    bright.write_text(on if lit else "0")
                except OSError:
                    return
                if stop.wait(ms / 1000):
                    return


# -- the logger -------------------------------------------------------------------


def _ask_for_shutdown() -> None:
    subprocess.run(["systemctl", "poweroff"], check=True, capture_output=True, text=True, timeout=30)


class CarLogger:
    def __init__(self, cfg: dict, open_elm: Callable[[], Elm327] | None = None, power=None,
                 uploader: sync.Uploader | None = None, poweroff: Callable[[], None] | None = None) -> None:
        self.cfg = cfg
        self.store = DriveStore(Path(cfg["data_dir"]) / "drives")
        self.open_elm = open_elm or self._open_serial
        self.power = power or power_board(cfg.get("power", "none"))
        self.uploader = uploader or sync.Uploader(cfg.get("token", ""), cfg.get("pc_hosts") or [],
                                                  int(cfg["receiver_port"]), int(cfg["discovery_port"]))
        self.poweroff = poweroff or _ask_for_shutdown
        self.led = Led(bool(cfg.get("led")))
        self.health = health.HealthLog(Path(cfg["data_dir"]), lambda: self.power.details())
        #: Every exchange with the adapter, as it was (``journal.py``); None when it is turned off.
        self.journal: journal_mod.Journal | None = None
        if cfg.get("journal"):
            self.journal = journal_mod.Journal(
                min_free_mb=float(cfg.get("min_free_mb") or 0),
                max_bytes=int(float(cfg.get("journal_max_mb") or 64) * 1024 * 1024))
        self._power_noted: object = "not yet"  #: the outside power as last written to the journal
        self.quit = threading.Event()
        self.power_lost = threading.Event()
        self.idle = threading.Event()     #: set while no drive is being recorded or saved
        self.idle.set()
        self._key_on_kept = False         #: this key on already has its record (``_keep_no_start``)
        self._carry_on = False            #: a recording ended with the key on: begin the next without waiting
        self._continues: str | None = None  #: the recording the next one carries on from (its journal was full)
        self._journal_trouble = False     #: the journal stopped mid-recording: the old logger until key off
        self.kick = threading.Event()     #: wakes the uploader early
        self.upload_lock = threading.Lock()
        self.monitor: Monitor | None = None
        self.state = "starting"
        self.last_upload: dict = {}       #: {"at", "found", "sent", "error"}
        self.power_lost_at: float | None = None
        #: When the outside power actually went (the confirmation comes power_off_confirm_s later).
        self.power_off_since: float | None = None
        self.mailbox = None  #: live.Mailbox once run() starts it
        self.recorder: recorder.Recorder | None = None  #: while it records
        self.update: dict = {}            #: the last self-update check (``piupdate.check``)
        self._update_at: float | None = None
        self.restart_pending = False      #: a self-update is installed and waits for a restart
        self._proven = False              #: this version has recorded something (``_update_works``)
        #: Drives that could not be sent for a reason of their own (a file that can't be read), and why.
        self.unsendable: dict[str, str] = {}
        self.restart_requested = False    #: quitting so systemd starts the updated version
        self._asked_off_at: float | None = None  #: when the shutdown was last asked for

    # -- connecting ---------------------------------------------------------

    def _open_serial(self) -> Elm327:
        port = self.cfg.get("port") or "auto"
        if port == "auto":
            port = find_adapter()
            if not port:
                raise TransportError("the OBDLink is not plugged in")
        return Elm327(SerialTransport(port))

    def _connect(self) -> Elm327 | None:
        try:
            elm = self.open_elm()
        except (TransportError, ElmError, OSError) as exc:
            self.state = f"waiting for the adapter: {exc}"
            return None
        self._journal_adapter(elm, "opened")
        try:
            elm.connect()
            return elm
        except (ElmError, TransportError, OSError) as exc:
            self.state = f"waiting for the truck: {exc}"
            try:
                elm.close()
            except Exception:
                pass
            return None

    # -- the main loop ------------------------------------------------------

    def sync_clock(self, now: float | None = None, synced: bool | None = None,
                   set_system: Callable[[int], bool] | None = None) -> str | None:
        """Keep the Pi's clock right away from the internet, with the power board's clock where it has one.

        At home the Pi gets the time from the internet: it is copied to the board. In the Jeep (no
        internet) the Pi's own clock only carries on from its last shutdown, so a board clock well
        ahead of it is copied to the Pi, and the drive gets the right date and time."""
        now = time.time() if now is None else now
        synced = clock_synced() if synced is None else synced
        try:
            board = self.power.rtc_time()
        except Exception:
            board = None
        if board is None:
            return None
        if synced:
            if abs(board - now) > 2 and self.power.set_rtc_time(int(now)):
                return "board clock set from the internet time"
            return None
        if board - now >= CLOCK_TRUST_GAP_S:
            if (set_system or _set_system_time)(board):
                log.info("set the clock from the power board: %s", time.ctime(board))
                return "Pi clock set from the power board"
        return None

    def run(self) -> None:
        self.health.attach()
        try:
            self._run()
        finally:
            self.health.detach()

    def _run(self) -> None:
        good = threading.Timer(GOOD_AFTER_S, self._update_survived)
        good.daemon = True
        good.start()
        if self.cfg.get("live_in_drive") and self.mailbox is None:
            try:
                from .live import Mailbox

                self.mailbox = Mailbox(Path(self.cfg.get("data_dir") or DEFAULTS["data_dir"]) / "live")
                self.mailbox.start()
            except Exception as exc:  # live questions are extra: the logger runs without them
                log.warning("live questions during drives are off: %r", exc)
                self.mailbox = None
        try:
            self.sync_clock()  # before anything is named by its start time
        except Exception as exc:
            log.warning("clock check failed: %r", exc)
        try:
            self.store.prune(int(self.cfg["keep_sent"]), int(self.cfg["min_free_mb"]))  # room to finish them
            for path in self.store.recover(speed_factor=float(self.cfg.get("speed_factor") or 1.0)):
                log.info("finished %s from its log after a power cut", path.name)
        except Exception as exc:  # whatever is left over, today's drive comes first
            log.warning("could not finish interrupted recordings: %r", exc)
        try:
            self.power.setup(self.cfg)
        except Exception as exc:
            log.warning("power board setup failed: %r", exc)
        threads = [threading.Thread(target=self._upload_loop, daemon=True),
                   threading.Thread(target=self._power_loop, daemon=True)]
        for t in threads:
            t.start()
        self._drive_loop()

    def _drive_loop(self) -> None:
        while not self.quit.is_set():
            if self.power_lost.is_set():
                self.state = "key off: saving and sending before shutting down"
                self.quit.wait(1)
                continue
            elm = self._connect()
            if elm is None:
                self.quit.wait(float(self.cfg["retry_s"]))
                continue
            try:
                self._wait_and_record(elm)
            except (ElmError, TransportError, OSError) as exc:
                self.state = f"lost the adapter: {exc}"
                log.info("%s", self.state)
            finally:
                try:
                    elm.close()
                except Exception:
                    pass
            self.quit.wait(2)

    def _recover_adapter(self, elm: Elm327) -> None:
        """Set the adapter up again after the crank knocked it out; reopen USB if that dropped.

        The new connection goes into ``elm`` itself, so whoever holds ``elm`` carries on with it."""
        try:
            elm.reinit()
            self.health.event(health.ADAPTER_RESET)
            return
        except (TransportError, OSError):
            pass
        try:
            fresh = self.open_elm()
        except (ElmError, TransportError, OSError) as exc:
            self.health.event(health.ADAPTER_FAILED, error=str(exc)[:200])
            raise
        try:
            elm.transport.close()
        except Exception:
            pass
        elm.transport = fresh.transport
        self._journal_adapter(elm, "reopened")
        elm.reinit()
        self.health.event(health.ADAPTER_REOPENED)

    # -- the journal ---------------------------------------------------------
    # Extra, all of it: none of these may raise, and a drive is recorded the same without them.

    def _journal_adapter(self, elm: Elm327, what: str) -> None:
        """Have ``elm`` note its exchanges in the journal, and note which adapter it is."""
        if self.journal is None:
            return
        try:
            kind = type(elm.transport).__name__
            self.journal.source = "simulator" if kind.startswith("Simulated") else "vehicle"
            elm.journal = self.journal
            self.journal.event("adapter", what=what, transport=kind)
        except Exception as exc:  # noqa: BLE001
            log.warning("journal: %r", exc)

    def _journal_begin(self, folder: Path, drive_id: str, kind: str, **about) -> None:
        if self.journal is None:
            return
        try:
            self.journal.open(folder / journal_mod.FILE, drive_id=drive_id, kind=kind,
                              vehicle=vehicles.current().key, logger_version=__version__,
                              logger_build=installed_build().get("build"), pi=socket.gethostname(), **about)
            self._power_noted = "not yet"  # so the drive's own journal says how the power stood
        except Exception as exc:  # noqa: BLE001
            log.warning("journal: %r", exc)

    def _journal_end(self, folder: Path, reason: str | None) -> dict | None:
        """Close the drive's journal and compress it. Returns what was written, for ``meta.json``."""
        if self.journal is None:
            return None
        try:
            if self.journal.recording:
                # What this logger made of the drive, for comparing with what the PC makes of the journal.
                self.journal.event("logger", what="ended", reason=reason)
            summary = self.journal.close()
            packed = journal_mod.pack(folder)
            return {**summary, "file": packed.name if packed else None}
        except Exception as exc:  # noqa: BLE001
            log.warning("journal: %r", exc)
            return {"error": repr(exc)}

    def _journal_event(self, kind: str, **fields) -> None:
        if self.journal is not None:
            self.journal.event(kind, **fields)

    def _rpm(self, elm: Elm327) -> float | None:
        """Engine speed, or None when the truck does not answer (key off)."""
        r = elm.read_pids(["rpm"]).get("rpm")
        return None if r is None else r.value

    def _engine_running(self, elm: Elm327) -> bool:
        rpm = self._rpm(elm)
        return rpm is not None and rpm >= float(self.cfg["engine_on_rpm"])

    def _wait_and_record(self, elm: Elm327) -> None:
        self.state = "waiting for the key"
        quiet_since = time.monotonic()
        self._key_on_kept = self._journal_trouble = False
        self._continues = None
        while not self.quit.is_set() and not self.power_lost.is_set():
            rpm = self._rpm(elm)
            if rpm is None:
                self._key_on_kept = False  # key off: the next key on is a new one
                self._journal_trouble = False
            if rpm is not None and rpm >= float(self.cfg["engine_on_rpm"]):
                if self._survey_wanted():
                    self.survey(elm)
                elif self._hunt_wanted():
                    self.hunt(elm)
                elif self._recorder_wanted():
                    self.record_journal(elm)
                else:
                    self.record(elm)
                quiet_since = time.monotonic()
                self.state = "waiting for the key"
            elif (rpm is not None and rpm < battery.CRANK_RPM and self.cfg.get("crank_capture")
                  and not self._survey_wanted() and not self._hunt_wanted()):
                # Key on, engine off: start now, so the crank is part of the drive.
                if self._recorder_wanted():
                    self.record_journal(elm, key_on=True)
                else:
                    self.record(elm, key_on=True)
                quiet_since = time.monotonic()
                self.state = "waiting for the key"
            elif time.monotonic() - quiet_since > 120:
                return  # reconnect now and then: a long wait may mean the adapter went to sleep
            if self._carry_on:
                self._carry_on = False  # a recording ended with the key still on: the next begins now
                continue
            self.quit.wait(2)

    # -- the recorder: the journal is the drive, and the PC makes the rest of it ------------------------

    RECORDER_FAULTS = "recorder-faults.json"
    RECORDER_TRIES = 2

    def _recorder_faults(self) -> dict:
        try:
            seen = json.loads((self._state_dir() / self.RECORDER_FAULTS).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        # A new build of the logger gets a fresh try.
        return seen if isinstance(seen, dict) and seen.get("build") == installed_build().get("build") else {}

    def _recorder_wanted(self) -> bool:
        """The recorder, unless it is switched off, the car's file doesn't allow it, there is no
        journal to write, or its own code failed ``RECORDER_TRIES`` times on this build: then the
        logger below records as it always has."""
        if self.cfg.get("recorder") != "new" or self.journal is None or self._journal_trouble:
            return False
        try:
            if not cars.load(vehicles.current().key).recorder:
                return False  # its file says no
        except Exception as exc:  # noqa: BLE001 - a car file that can't be read: the old logger needs none
            log.warning("no car file for the recorder: %r", exc)
            return False
        return int(self._recorder_faults().get("faults") or 0) < self.RECORDER_TRIES

    def _recorder_fault(self, exc: BaseException) -> None:
        seen = self._recorder_faults()
        seen = {"build": installed_build().get("build"), "faults": int(seen.get("faults") or 0) + 1, "last": repr(exc)[:300]}
        log.error("the recorder failed (%d of %d before the old logger takes over): %r",
                  seen["faults"], self.RECORDER_TRIES, exc)
        try:
            _write_durable(self._state_dir() / self.RECORDER_FAULTS, json.dumps(seen))
        except OSError as again:
            log.warning("could not note the recorder's fault: %r", again)

    def record_journal(self, elm: Elm327, key_on: bool = False) -> Path | None:
        """Record from now until the key goes off, with the recorder. Returns the finished folder.

        The folder holds the journal, the hidden items and the Pi's own health log; the PC makes
        the rows and the report when it arrives. A fault in the recorder's own code ends this
        recording (what it kept is still sent) and counts against it; see ``_recorder_wanted``.
        With no journal to write (a full card), the old logger records this one."""
        cfg = self.cfg
        drive_id, folder = self.store.new()
        clock, synced = _Stopwatch(), clock_synced()
        continues, self._continues = self._continues, None
        self._journal_begin(folder, drive_id, "key on", recorder=recorder.VERSION,
                            speed_factor=float(cfg.get("speed_factor") or 1.0), tires=cfg.get("tires"),
                            engine_on_rpm=float(cfg["engine_on_rpm"]), notes=cfg.get("notes", ""),
                            **({"continues": continues} if continues else {}))
        notes = self.journal
        if notes is None or not notes.recording:
            log.warning("no journal for %s (%s): recording it with the old logger", drive_id, notes and notes.error)
            self.store.discard(folder)
            return self.record(elm, key_on=key_on)
        self.idle.clear()
        self.health.begin(folder)
        self.state = "key on: reading codes before the start (wait for blink code 13)"
        self.led.show("solid")
        log.info("recording %s with the recorder", drive_id)
        rec, reason, fault, items, search = None, None, None, None, None
        try:
            rec = self.recorder = recorder.Recorder(
                elm, cars.load(vehicles.current().key), notes=notes, engine_on_rpm=float(cfg["engine_on_rpm"]),
                key_off_s=float(cfg.get("key_off_quiet_s") or 10.0),
                adapter_gone_s=float(cfg.get("drive_ride_through_s") or 20.0),
                # A start is watched for (engine speed and voltage as fast as they answer) this long
                # after the key came on, as the old logger does.
                crank_watch_s=float(cfg.get("crank_wait_s") or 600), recover=self._recover_adapter)

            def tell(what: str) -> None:
                if what == "running":
                    self.state = "recording a drive"
                    self.led.show("heartbeat")
                elif not rec.engine_ran or what == "engine off":
                    self.state = ("ready to crank (key on, watching the battery voltage)" if rec.ready
                                  else "key on: reading codes before the start (wait for blink code 13)")
                    self.led.show("ready" if rec.ready else "solid")

            rec.tell = tell
            items = self._add_hidden_items(rec)
            search = self._add_pid_search(rec, folder)
            self._add_live_questions(rec)
            reason = rec.run(_Either(self.quit, self.power_lost))
        except Exception as exc:  # noqa: BLE001 - the recorder's own code: the old logger is the way back
            fault, reason = exc, f"the recorder failed: {exc!r}"[:200]
            self._recorder_fault(exc)
        finally:
            elm.gate, elm.fast = None, False
            self.recorder = None
        try:
            self.state = "saving the drive"
            extras = {}
            for name, extra in (("item_watch", items), ("pid_search", search)):
                if extra is not None:
                    try:
                        extras[name] = {**extra.finish(), **({"error": extra.gave_up} if extra.gave_up else {})}
                    except Exception as exc:  # noqa: BLE001
                        extras[name] = {"error": repr(exc)}
            if self.power_lost.is_set():
                reason = KEY_OFF_POWER
            elif self.quit.is_set():
                reason = "logger stopped"
            elif reason == recorder.CAR_QUIET:
                reason = KEY_OFF_QUIET
            elif reason == recorder.JOURNAL_STOPPED:
                # The key is still on. At its size limit the next recording begins at once, with a
                # new journal. Stopped for anything else (the card, a write that failed), the old
                # logger records until the key goes off: it needs no journal.
                self._carry_on = True
                if notes.error == journal_mod.AT_ITS_LIMIT:
                    reason, self._continues = CARRIED_ON, drive_id
                else:
                    self._journal_trouble = True
                    reason = f"the journal stopped ({notes.error}); the logger carries on without it"[:200]
                log.warning("recording %s ends here: %s", drive_id, reason)
            journal_info = self._journal_end(folder, reason)
            ran = bool(rec and rec.engine_ran)
            duration = rec.seconds if rec else 0.0
            if fault is None:
                if rec.ready:
                    self._update_works()
                # What is worth keeping, by the old logger's rules: any recording with a dip of the
                # battery in it (a crank, a starter click); else a drive of ``min_drive_s``, or a key
                # on without a start of ``no_start_min_s``, once per key on.
                # A recording that carries on from a full journal is the end of that drive: kept, however short.
                dipped = bool(battery.no_start(rec.watched)["dips"]) if rec.watched else False
                keep = dipped or bool(continues) or (duration >= float(cfg["min_drive_s"]) if ran else
                                  not self._key_on_kept and duration >= float(cfg.get("no_start_min_s") or 0))
                if not keep:
                    log.info("recording %s (%.0f s, engine %s) not kept", drive_id, duration,
                             "ran" if ran else "never ran")
                    self.store.discard(folder)
                    return None
            self._key_on_kept = reason not in (KEY_OFF_QUIET, KEY_OFF_POWER)  # the key may still be on
            meta = {
                "drive_id": drive_id, **clock.epochs(), "duration_s": round(duration, 1), "samples": None,
                "end_reason": reason, "started_at_key_on": key_on, "engine_started": ran,
                "clock_synced_at_start": synced, "error": None if fault is None else repr(fault)[:300],
                "recovered": False, "recorder": recorder.VERSION, "logger_version": __version__,
                "pi": socket.gethostname(),
            }
            if not ran:
                meta["kind"] = sync.NO_START
            if continues:
                meta["continues"] = continues
            if journal_info is not None:
                meta["journal"] = journal_info
            meta.update(extras)
            self.health.end()
            meta["pi_health"] = health.summary(folder)
            final = self.store.finish(folder, meta)
            log.info("saved %s (%s)", final.name, reason)
            return final
        finally:
            if self.journal is not None:
                self.journal.close()
            self.health.end()
            self.led.recording(False)
            self.idle.set()
            self.kick.set()

    def _add_hidden_items(self, rec: "recorder.Recorder"):
        """The hidden items (``itemwatch.py``) as one more question: a few each time. Their answers
        are in the journal like every other, and the PC makes items.csv from it."""
        try:
            items = itemwatch.ItemWatch.for_logger(self.cfg)
            if items is None:
                return None
            items.start(None)
        except Exception as exc:  # noqa: BLE001 - a damaged item list must not cost the drive
            log.warning("hidden items not read this drive: %r", exc)
            return None
        # Not while a start is watched for; about once a pass of the old logger while the engine runs.
        self._add_extra(rec, "hidden items", items, lambda r: items.read_some(r.elm, r.seconds),
                        recorder.pace(None, 5.0, recorder.PASS_S))
        return items

    def _add_pid_search(self, rec: "recorder.Recorder", folder: Path):
        """The search for published PIDs (``pidsearch.py``; the Trax only), a few after each pass."""
        try:
            search = pidsearch.PidSearch.for_logger(self.cfg)
            if search is None:
                return None
            search.start(folder)
        except Exception as exc:  # noqa: BLE001
            log.warning("no PID search this drive: %r", exc)
            return None
        last = {"asked": rec.heard_at, "on_card": time.monotonic()}

        def read(r: "recorder.Recorder") -> None:
            # It takes silence for "not there" at its next turn, so that comes only once the car has
            # answered in between: at key off everything is silent.
            if r.heard_at <= last["asked"]:
                return
            last["asked"] = r.clock()
            try:
                search.read_some(r.elm, r.seconds, r.speed)
            finally:
                if time.monotonic() - last["on_card"] >= journal_mod.SYNC_S:
                    last["on_card"] = time.monotonic()
                    search.flush(to_disk=True)

        self._add_extra(rec, "PID search", search, read, recorder.pace(None, 1.0, recorder.PASS_S))
        return search

    @staticmethod
    def _add_extra(rec: "recorder.Recorder", name: str, extra, read: Callable, paces: dict) -> None:
        """``read`` as one more question. It is dropped, and ``extra.gave_up`` says why, when it has a
        fault of its own or keeps silencing the adapter: the drive matters more."""
        extra.gave_up, drops = None, [0]

        def ask(r: "recorder.Recorder") -> None:
            try:
                read(r)
                drops[0] = 0
            except (TransportError, OSError) as exc:
                drops[0] += 1
                if drops[0] >= ITEM_DROPS_MAX:
                    extra.gave_up, question.done = repr(exc), True
                raise
            except ElmError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("%s stopped: %r", name, exc)
                extra.gave_up, question.done = repr(exc), True

        question = rec.add(name, ask, paces)

    def _add_live_questions(self, rec: "recorder.Recorder") -> None:
        """Questions the PC sends during a drive (``live.Mailbox``), answered in between."""
        mailbox = self.mailbox
        if mailbox is None:
            return

        def ask(r: "recorder.Recorder") -> None:
            try:
                mailbox.answer_some(r.elm)
            except (TransportError, OSError):
                raise
            except Exception as exc:  # noqa: BLE001 - a fault here must not end the drive
                log.warning("live question failed: %r", exc)

        rec.add("questions from the PC", ask, recorder.pace(1.0, 0.5, 0.5))

    def record(self, elm: Elm327, key_on: bool = False) -> Path | None:
        """Record one drive, until the engine stops or the power goes. Returns the finished folder.

        With ``key_on`` the engine is not running yet: the recording starts now and watches
        the voltage for the crank, then carries on as the drive. If the engine is never
        started (key turned off again, or left on for ``crank_wait_s``), it is kept as a
        "key on, no start" with its voltage trace and codes (see ``_keep_no_start``), also
        when the adapter never answered again (end reason ``CRANK_LOST``).
        """
        cfg = self.cfg
        drive_id, folder = self.store.new()
        clock, synced = _Stopwatch(), clock_synced()
        try:
            items = itemwatch.ItemWatch.for_logger(cfg)
        except Exception as exc:  # a damaged item list must not cost the drive
            log.warning("hidden items not read this drive: %r", exc)
            items = None
        try:
            search = pidsearch.PidSearch.for_logger(cfg)
        except Exception as exc:
            log.warning("no PID search this drive: %r", exc)
            search = None
        monitor = Monitor(elm, folder, notes=cfg.get("notes", ""), speed_factor=float(cfg.get("speed_factor") or 1.0),
                          tires=cfg.get("tires"), sync_every_s=float(cfg["sync_every_s"]),
                          crank_focus=key_on, items=items, search=search, live=self.mailbox,
                          ride_through_s=float(cfg.get("crank_ride_through_s") or 0) if key_on else 0.0,
                          drive_ride_through_s=float(cfg.get("drive_ride_through_s") or 0),
                          recover=self._recover_adapter, engine_on_rpm=float(cfg["engine_on_rpm"]))
        self.idle.clear()
        self.health.begin(folder)
        self._journal_begin(folder, drive_id, "drive", started_at_key_on=key_on,
                            # What the PC needs to work the drive out the way this logger did.
                            speed_factor=float(cfg.get("speed_factor") or 1.0), tires=cfg.get("tires"),
                            engine_on_rpm=float(cfg["engine_on_rpm"]), notes=cfg.get("notes", ""))
        # Where this recording's own clock stands (the elapsed_s of log.csv), so the two can be lined up.
        self._journal_event("logger", what="recording", elapsed=round(monitor.clock(), 3))
        self.monitor = monitor
        self.state = "key on: reading codes before the start (wait for blink code 13)" if key_on else "recording a drive"
        self.led.show("solid" if key_on else "heartbeat")
        log.info("recording %s%s", drive_id, " from key on" if key_on else "")
        monitor.start()
        started = not key_on
        key_on_at, reason = time.monotonic(), None
        try:
            while reason is None:
                self.quit.wait(0.25 if not started else 1)
                if not started and (monitor.engine_on_at is not None or monitor.engine_ran):
                    # (engine_ran alone: it ran while the codes were read and had stopped by the first sample)
                    started = monitor.engine_ran = True
                    log.info("engine started")
                    self.state = "recording a drive"
                    self.led.show("heartbeat")
                if not started:
                    if monitor.ready_to_crank:
                        self.state = "ready to crank (key on, watching the battery voltage)"
                        self.led.show("ready")
                    elif monitor.crank.done:
                        self.led.show("heartbeat")  # cranked; waiting for the rpm to climb
                if not monitor.running:
                    reason, probed = monitor.error or "recording stopped", None
                    if not started and monitor.engine_ran:
                        started = True  # seen while the codes were read, and lost before the first sample
                    elif not started and monitor.lost_contact is not None:
                        probed = self._probe_engine(elm)
                        if probed == "running":
                            started = True  # it did start: this is not a "no start"
                            _engine_did_start(folder)
                    if (not monitor.engine_ran and monitor.crank_gaps and monitor.crank_gaps[-1]["to_s"] is None
                            and (monitor.crank.result or battery.dips(monitor.voltage_trace))
                            and not self.power_lost.is_set()):
                        reason = CRANK_LOST
                    elif monitor.lost_contact is not None:
                        reason = self.end_reason(elm, monitor.lost_contact, monitor.last_readings(), lost=reason,
                                                 probed=probed)
                elif self.quit.is_set():
                    reason = "logger stopped"
                elif self.power_lost.is_set():
                    reason = KEY_OFF_POWER
                elif not started and time.monotonic() - key_on_at >= float(cfg.get("crank_wait_s") or 600):
                    reason = NOT_STARTED
                elif started and monitor.engine_off_for_s >= float(cfg["engine_off_s"]):
                    reason = "engine off"
            self.state = "saving the drive"
            monitor.stop()
            monitor.join(180)
            journal_info = self._journal_end(folder, reason)
            if monitor.fault is not None and not isinstance(monitor.fault, OSError):  # not a full or bad card
                self._update_broke()
            elif monitor.count and not monitor.running and (monitor.error is None or monitor.lost_contact is not None):
                self._update_works()
            duration = monitor.recorded_s
            if started:
                self._key_on_kept = reason == "engine off"  # the key is still on
            else:
                keep = self._keep_no_start(monitor)
                self._key_on_kept = reason == NOT_STARTED and (keep or self._key_on_kept)
                if not keep:
                    log.info("key on without a start (%s), not kept", reason)
                    self.store.discard(folder)
                    return None
                duration = battery.no_start(monitor.voltage_trace)["seconds"]
                _add_end_reason(folder, reason)
            if started and duration < float(cfg["min_drive_s"]) and monitor.crank.result is None:
                log.info("drive %s too short (%.0f s), not kept", drive_id, duration)
                self.store.discard(folder)
                return None
            meta = {
                "drive_id": drive_id, **clock.epochs(),
                "duration_s": round(duration, 1), "samples": monitor.count, "end_reason": reason,
                "started_at_key_on": key_on, "engine_started": started,
                "clock_synced_at_start": synced, "error": monitor.error, "recovered": False,
                "logger_version": __version__, "pi": socket.gethostname(),
            }
            if not started:
                meta["kind"] = sync.NO_START
            if journal_info is not None:
                meta["journal"] = journal_info
            self.health.end()
            meta["pi_health"] = health.summary(folder)
            final = self.store.finish(folder, meta)
            log.info("saved %s (%s)", final.name, reason)
            return final
        finally:
            if self.journal is not None:
                self.journal.close()  # when something above went wrong before it was closed
            self.health.end()
            self.monitor = None
            self.led.recording(False)
            self.idle.set()
            self.kick.set()

    def _keep_no_start(self, monitor: Monitor) -> bool:
        """Whether a key on whose engine never ran is worth a record.

        Always when the voltage dipped (a crank, a starter click). Otherwise once per key
        on, and only when the key was on for ``no_start_min_s``: a key left on for an hour,
        or on after the drive just saved, doesn't fill the card with records of nothing."""
        n = battery.no_start(monitor.voltage_trace)
        if monitor.crank.result is not None or n["dips"]:
            return True
        return not self._key_on_kept and n["seconds"] >= float(self.cfg.get("no_start_min_s") or 0)

    # -- transmission temperature hunt -------------------------------------

    def _hunt_marker(self) -> Path:
        return Path(self.cfg.get("data_dir") or DEFAULTS["data_dir"]) / "trans-hunt.done"

    def _hunt_wanted(self) -> bool:
        return bool(self.cfg.get("trans_hunt")) and not self._hunt_marker().exists()

    def hunt(self, elm: Elm327) -> Path | None:
        """Use one drive to find where the truck reports transmission temperature.

        Scans the manufacturer data items over and over while the engine runs: the
        first pass is cold, later ones warmer. The items whose value climbs with
        time are the candidates. Read-only requests, one at a time. No normal log
        is recorded for this drive. Saved and sent to the PC like any drive.
        """
        ranges = []
        for module, service, start, end in self.cfg.get("trans_hunt_ranges") or DEFAULTS["trans_hunt_ranges"]:
            ranges.append((module, int(service, 16), int(start, 16), int(end, 16)))
        drive_id, folder = self.store.new()
        clock, synced, t0 = _Stopwatch(), clock_synced(), time.monotonic()
        self.idle.clear()
        self.state = "transmission temperature hunt (no normal log this drive)"
        self.led.recording(True)
        log.info("transmission hunt %s", drive_id)
        passes: list[dict] = []
        reason = None
        try:
            while reason is None:
                n = len(passes) + 1
                one = {"pass": n, "started_s": round(time.monotonic() - t0, 1), "scans": {}}
                for module, service, a, b in ranges:
                    if self.quit.is_set() or self.power_lost.is_set():
                        break
                    result = scan_mod.run(elm, module, [(service, a, b)], label=f"pass {n}")
                    one["scans"][f"{module}-{service:02X}-{a:X}-{b:X}"] = result
                one["ended_s"] = round(time.monotonic() - t0, 1)
                if one["scans"]:
                    passes.append(one)
                    _write_durable(folder / f"hunt-pass-{n:02d}.json", json.dumps(one, indent=2))
                if self.quit.is_set():
                    reason = "logger stopped"
                elif self.power_lost.is_set():
                    reason = KEY_OFF_POWER
                elif not self._engine_running(elm):
                    reason = "engine off"
        except (ElmError, TransportError, OSError) as exc:
            last = {}
            for p in passes[-1:]:
                last = dict(next(iter(p["scans"].values()), {}).get("engine_readings_at_start", {}))
            reason = self.end_reason(elm, exc, last)
        finally:
            self.led.recording(False)
        try:
            if not passes:
                self.store.discard(folder)
                return None
            summary = hunt_summary(passes)
            _write_durable(folder / "hunt-summary.json", json.dumps(summary, indent=2))
            _write_durable(folder / "report.md", hunt_markdown(summary, reason))
            duration = time.monotonic() - t0
            meta = {
                "drive_id": drive_id, **clock.epochs(),
                "duration_s": round(duration, 1), "samples": 0, "end_reason": reason,
                "kind": "transmission temperature hunt", "passes": len(passes),
                "clock_synced_at_start": synced, "error": None, "recovered": False,
                "logger_version": __version__, "pi": socket.gethostname(),
            }
            final = self.store.finish(folder, meta)
            _write_durable(self._hunt_marker(), json.dumps({"drive_id": drive_id, "at": time.time()}))
            log.info("saved transmission hunt %s (%d passes, %s)", final.name, len(passes), reason)
            return final
        finally:
            self.idle.set()
            self.kick.set()

    # -- full data survey ----------------------------------------------------

    def _survey_state(self) -> Path:
        return Path(self.cfg.get("data_dir") or DEFAULTS["data_dir"]) / "survey" / "state.json"

    def _survey_armed(self) -> Path:
        """Present when a one-time survey session is wanted at the next engine start."""
        return self._survey_state().parent / SURVEY_ARMED

    def _survey_session(self) -> bool:
        """A one-time session is armed (the survey is otherwise off) and mapping is left."""
        if self.cfg.get("survey") or not self._survey_armed().exists():
            return False
        state = survey_mod.load_state(self._survey_state())
        if state["stage"] in ("obd", "listen", "map") and survey_mod.work_left(state):
            return True
        self._survey_armed().unlink(missing_ok=True)  # nothing left to map
        return False

    def _survey_mapping_left(self) -> bool:
        state = survey_mod.load_state(self._survey_state())
        return state["stage"] in ("obd", "listen", "map") and survey_mod.work_left(state)

    def arm_survey(self) -> bool:
        """Run the survey once at the next engine start. False when the mapping is already done."""
        if not self._survey_mapping_left():
            return False
        armed = self._survey_armed()
        armed.parent.mkdir(parents=True, exist_ok=True)
        _write_durable(armed, json.dumps({"armed_at": time.time()}))
        return True

    def apply_requests(self, requests: dict) -> None:
        """Carry out what the app asked for in the reply to a check-in."""
        want = requests.get("survey")
        if want == "arm" and not self._survey_armed().exists():
            if self.arm_survey():
                log.info("survey session armed from the app: it runs at the next engine start")
            else:
                log.info("the app asked for a survey session, but the mapping is already done")
        elif want == "disarm" and self._survey_armed().exists():
            self._survey_armed().unlink(missing_ok=True)
            log.info("survey session disarmed from the app")
        if requests and not self.quit.is_set():
            try:  # tell the PC at once, so the app shows "ready" without waiting a whole round
                self.uploader.send_status(self.status())
            except sync.ReceiverError:
                pass

    def _survey_wanted(self) -> bool:
        if self._survey_session():
            return True
        if not self.cfg.get("survey"):
            return False
        return survey_mod.work_left(survey_mod.load_state(self._survey_state()))

    def _survey_progress(self, text: str) -> None:
        """Log survey progress and put it in the state the check-ins send to the PC."""
        log.info("survey: %s", text)
        self.state = f"full data survey (no normal log this drive): {text}"

    def survey(self, elm: Elm327) -> Path | None:
        """Carry the full survey forward for one drive (see ``survey.py``). Sent to the PC like a drive.

        In a one-time session (armed, survey otherwise off) it runs only while the truck
        sits still and ends when the mapping is done or the truck moves; the session is
        then used up and the normal log takes over.
        """
        session = self._survey_session()
        self._survey_state().parent.mkdir(parents=True, exist_ok=True)
        drive_id, folder = self.store.new()
        clock, synced, t0 = _Stopwatch(), clock_synced(), time.monotonic()
        self.idle.clear()
        self.state = "full data survey (no normal log this drive)"
        self.led.recording(True)
        log.info("survey drive %s", drive_id)
        self._journal_begin(folder, drive_id, "survey")
        on_rpm = float(self.cfg["engine_on_rpm"])
        try:
            job = survey_mod.Survey(
                elm, self._survey_state(), folder,
                keep_going=lambda: not (self.quit.is_set() or self.power_lost.is_set()),
                listen_s=float(self.cfg.get("survey_listen_s") or 30), log=self._survey_progress,
                end_reason=lambda exc, ctx: self.end_reason(elm, exc, ctx))
            reason = job.run(lambda ctx: ctx.get("rpm", 0) >= on_rpm, session=session)
            if session:
                self._survey_armed().unlink(missing_ok=True)
            if self.power_lost.is_set() and reason != KEY_OFF_POWER:
                reason = KEY_OFF_POWER
                job.set_ended(reason)  # keep report.md and survey-drive.json in step with meta.json
            meta = {
                "drive_id": drive_id, **clock.epochs(),
                "duration_s": round(time.monotonic() - t0, 1), "samples": 0, "end_reason": reason,
                "kind": "full data survey session" if session else "full data survey",
                "survey_stage": job.state["stage"],
                "clock_synced_at_start": synced, "error": None, "recovered": False,
                "logger_version": __version__, "pi": socket.gethostname(),
            }
            journal_info = self._journal_end(folder, reason)
            if journal_info is not None:
                meta["journal"] = journal_info
            final = self.store.finish(folder, meta)
            log.info("saved survey drive %s (%s)", final.name, reason)
            return final
        finally:
            if self.journal is not None:
                self.journal.close()
            self.led.recording(False)
            self.idle.set()
            self.kick.set()

    # -- how a drive ended ------------------------------------------------------

    def end_reason(self, elm: Elm327, exc: BaseException, last: dict | None, lost: str | None = None,
                   probed: str | None = None) -> str:
        """Why the truck stopped answering: the key went off, or a real loss of contact.

        On a JK the OBD port keeps its 12 V after key off (until a door opens), so at key
        off the bus goes quiet first (CAN ERROR) and the power board sees the power go
        seconds or minutes later. So: power already gone, or going within a few seconds,
        is a key off. Otherwise, if the truck was stopped and idling, ask for rpm and speed
        (read-only, service 01) for a few seconds: no answer, or the engine not turning,
        is a key off too. A truck that was moving, or still answers with the engine
        running, really lost contact. The last speed can be a second or two old, so a truck that
        was only rolling to a stop still counts as a key off when the power goes; at speed the
        power going at the same moment means the plug came out. ``last`` is the last reading (metric keys); ``probed`` is
        what ``_probe_engine`` said, when that was asked already.
        """
        cfg = self.cfg
        lost = lost or f"lost contact with the truck: {exc}"
        last = last or {}
        if self.power_lost.is_set():
            return KEY_OFF_POWER
        fast = last.get("speed", 0) > KEY_OFF_MAX_KMH
        if self.power.name != "none" and not fast and self._power_goes(float(cfg.get("key_off_power_wait_s") or 0)):
            return KEY_OFF_POWER
        if last.get("speed", 0) > 0 or last.get("rpm", 0) > float(cfg.get("idle_max_rpm") or 1200):
            return lost  # moving, or revving: not the way a key off looks
        found = probed or self._probe_engine(elm)
        if found == "running":
            log.info("the truck answers again with the engine running: a real loss of contact")
            return lost
        if self._power_is_off():
            return KEY_OFF_POWER
        return lost if found == "gone" else KEY_OFF_QUIET

    def _power_is_off(self) -> bool:
        """The board sees no outside power right now, whether or not that was confirmed yet
        (the confirmation, ``power_off_confirm_s``, is for shutting down and takes minutes)."""
        return self.power_lost.is_set() or self._off_since is not None

    def _power_goes(self, wait_s: float) -> bool:
        """Whether the outside power is off, or goes off within ``wait_s``."""
        deadline = time.monotonic() + wait_s
        while not self._power_is_off():
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            self.power_lost.wait(min(left, 0.2))
        return True

    def _probe_engine(self, elm: Elm327) -> str:
        """Ask for rpm and speed for a few seconds after the truck stopped answering.

        "running" (or rolling), "gone" (the adapter itself went away) or "quiet"."""
        cfg = self.cfg
        on_rpm = float(cfg["engine_on_rpm"])
        deadline = time.monotonic() + float(cfg.get("key_off_probe_s") or 0)
        adapter_gone = False
        while not self.quit.is_set():
            rpm = speed = None
            try:
                rpm = elm.read_pid("rpm")       # 01 0C
                speed = elm.read_pid("speed")   # 01 0D
                adapter_gone = False
            except ElmError:
                pass
            except (TransportError, OSError):
                adapter_gone = True
            if (rpm is not None and rpm.value >= on_rpm) or (speed is not None and speed.value > 0):
                return "running"
            if self.power_lost.is_set() or time.monotonic() >= deadline:
                break
            self.quit.wait(float(cfg.get("key_off_probe_every_s") or 1))
        return "gone" if adapter_gone else "quiet"

    # -- uploading ----------------------------------------------------------

    _woke_at: float | None = None  #: time.monotonic() of the last Wake-on-LAN packet

    def waiting_for_wake(self, now: float | None = None) -> bool:
        """A sleeping PC was woken a moment ago and may still be starting up."""
        if self._woke_at is None:
            return False
        now = time.monotonic() if now is None else now
        return now - self._woke_at < float(self.cfg.get("wake_wait_s") or 0)

    def _upload_loop(self) -> None:
        while not self.quit.is_set():
            every = float(self.cfg["retry_s"]) if self.waiting_for_wake() else float(self.cfg["upload_every_s"])
            self.kick.wait(every)
            self.kick.clear()
            if self.quit.is_set():
                return
            try:
                self.upload_round()
            except Exception as exc:  # keep trying next round
                log.warning("upload round failed: %r", exc)

    def _state_dir(self) -> Path:
        return Path(self.cfg.get("data_dir") or DEFAULTS["data_dir"])

    def maybe_update(self, now: float | None = None) -> dict | None:
        """Update from the PC's copy when home, idle and every drive is sent. See ``piupdate.py``."""
        from . import piupdate

        now = time.monotonic() if now is None else now
        if not self.cfg.get("auto_update") or self.restart_pending or not self.idle.is_set():
            return None
        if self._update_at is not None and now - self._update_at < float(self.cfg.get("update_every_s") or 0):
            return None
        self._update_at = now
        try:
            self.update = {**piupdate.check(self.uploader, self._state_dir()), "at": time.time()}
        except Exception as exc:  # an update problem never costs a drive
            self.update = {"state": "failed", "error": str(exc), "at": time.time()}
        if self.update["state"] == "updated":
            self.restart_pending = True
        elif self.update["state"] == "failed":
            log.warning("self-update: %s", self.update.get("error"))
        return self.update

    def _restart_if_updated(self) -> None:
        """Start the new version now if that's safe: on outside power and no drive going.
        On the board's battery (the key-off shutdown), or when the board can't say, it waits
        for the next round or the next boot instead."""
        if self.restart_pending and self.idle.is_set() and not self.power_lost.is_set() \
                and (self.power.name == "none" or self.power.external() is True):
            log.info("restarting to run the updated logger")
            self.restart_requested = True
            self.quit.set()

    def _update_survived(self) -> None:
        """A minute after the start: this start doesn't count against a version on trial."""
        from . import piupdate

        if not self.quit.is_set():
            try:
                piupdate.survived(self._state_dir())
            except OSError as exc:
                log.warning("could not note that the update runs: %r", exc)

    def _update_works(self) -> None:
        """This version has recorded: an update on trial is kept from now on."""
        from . import piupdate

        if self._proven:
            return
        self._proven = True
        try:
            piupdate.mark_good(self._state_dir())
        except OSError as exc:
            log.warning("could not mark the update good: %r", exc)

    def _update_broke(self) -> None:
        """This version's own code broke off the recording: twice in a row and an update on trial is undone."""
        from . import piupdate

        try:
            undo = piupdate.recording_failed(self._state_dir())
        except OSError as exc:
            log.warning("could not count the failed recording against the update: %r", exc)
            return
        if undo and not self.power_lost.is_set():
            self.restart_requested = True
            self.quit.set()  # systemd starts it again, and the previous version is put back first

    def status(self) -> dict:
        return {
            "pi": socket.gethostname(), "logger_version": __version__, "logger_build": installed_build(),
            "state": self.state,
            "ready_to_crank": bool((self.monitor and self.monitor.ready_to_crank)
                                   or (self.recorder and self.recorder.ready and not self.recorder.engine_ran)),
            "survey_session_armed": self._survey_armed().exists(),
            "survey_mapping_done": not self._survey_mapping_left(),
            "drives_waiting": len(self.store.pending()), "drives_on_pi": len(self.store.finished()),
            "free_mb": round(_free_mb(self.store.root)), "power_board": self.power.name,
            "clock_synced": clock_synced(), "time": time.time(), **self.power.details(),
            "update": self.update or None, "update_waiting_for_restart": self.restart_pending,
            "update_rolled_back": _rolled_back(self._state_dir()) or None,
            "drives_not_sendable": self.unsendable or None, "recordings_set_aside": self.store.set_aside() or None,
            "settings_problem": self.cfg.get("settings_problem"),
        }

    def upload_round(self) -> dict:
        """Find the PC and send whatever it doesn't have yet."""
        with self.upload_lock:
            result: dict = {"at": time.time(), "found": False, "sent": 0, "error": None}
            pending = self.store.pending()
            self.unsendable = {}  # tried again every round
            base = self.uploader.find()
            if base:
                result["found"] = True
                try:
                    self.sync_clock()  # home, on the internet: keep the board's clock right for the next drive
                except Exception as exc:
                    log.warning("clock check failed: %r", exc)
                for path in pending:
                    try:
                        pc_folder = self.uploader.upload_drive(path, path.name, self.store.meta(path))
                        self.store.mark_sent(path, pc_folder)
                        result["sent"] += 1
                        log.info("sent %s to the PC as %r", path.name, pc_folder)
                    except sync.DriveRefused as exc:
                        self._skip_drive(path, exc)
                    except sync.ReceiverError as exc:
                        result["error"] = str(exc)
                        log.warning("could not send %s: %s", path.name, exc)
                        break
                    except Exception as exc:  # a file on the card that can't be read
                        self._skip_drive(path, exc)
                if not result["error"] and not self.waiting():
                    self.maybe_update()
                try:
                    self.apply_requests(self.uploader.send_status(self.status()))
                except sync.ReceiverError:
                    pass
                self._restart_if_updated()
            elif any(p.name not in self._skipped_before for p in pending) and self.cfg.get("wake_mac"):
                now = time.monotonic()
                if self._woke_at is None or now - self._woke_at >= float(self.cfg.get("wake_every_s") or 0):
                    if sync.wake(str(self.cfg["wake_mac"])):
                        self._woke_at = now
                        result["woke"] = True
                        log.info("no receiver answered; sent a wake-up to %s", self.cfg["wake_mac"])
            self.store.prune(int(self.cfg["keep_sent"]), int(self.cfg["min_free_mb"]))
            self._skipped_before = self.unsendable if base else self._skipped_before
            self.last_upload = result
            return result

    _skipped_before: dict = {}  #: ``unsendable`` when the PC was last there: not worth waking it for

    def _skip_drive(self, path: Path, exc: BaseException) -> None:
        """One drive that can't be sent must not hold up the others, the check-in or an update."""
        self.unsendable[path.name] = str(exc) or repr(exc)
        log.warning("%s can't be sent, carrying on with the others: %r", path.name, exc)

    def waiting(self) -> list[Path]:
        """Finished drives the PC doesn't have yet and could get."""
        return [p for p in self.store.pending() if p.name not in self.unsendable]

    # -- power ------------------------------------------------------------------

    def _power_loop(self) -> None:
        while not self.quit.is_set():
            self.check_power(time.monotonic(), self.power.external())
            if self.quit.wait(1):
                return

    _off_since: float | None = None
    _answered_at: float = 0.0  #: when the board last said whether there is outside power

    def check_power(self, now: float, external: bool | None) -> None:
        """One look at the outside power. Separate from the loop so it can be tested step by step."""
        cfg = self.cfg
        if external != self._power_noted:
            self._power_noted = external
            self._journal_event("power", outside=external)  # True, False, or None: the board didn't say
        if external is None:
            # The board didn't answer this time: that says nothing either way. Only when it goes on
            # for a while could the power have come back unseen, and the count starts over.
            if self._off_since is None:
                return
            if not self.power_lost.is_set() and now - self._answered_at > POWER_UNKNOWN_S:
                self._off_since = None
                return
        elif external is False:
            self._answered_at = now
            self._off_since = self._off_since if self._off_since is not None else now
        else:
            self._answered_at = now
            self._off_since = None
            if self.power_lost.is_set():
                log.info("power is back, carrying on")
                self.power_lost.clear()
                self.power_lost_at = None
                self.power_off_since = None
                self._asked_off_at = None
            return
        if (external is False and not self.power_lost.is_set()
                and now - self._off_since >= float(cfg["power_off_confirm_s"])):
            log.info("outside power is gone (key off)")
            self.power_lost_at = now
            self.power_off_since = self._off_since
            self.power_lost.set()
            self.last_upload = {}
            self.kick.set()
        if self.power_lost.is_set() and self.ready_to_power_off(now):
            self._shut_down(now)

    def _shut_down(self, now: float) -> None:
        """Ask for the shutdown, and keep running until systemd stops this program as part of it.

        Ending here instead takes the request down too: when a service's program ends, systemd ends
        everything the program had started, ``systemctl`` included, and then starts the logger again."""
        if self._asked_off_at is not None and now - self._asked_off_at < POWER_OFF_AGAIN_S:
            return
        self._asked_off_at = now
        log.info("shutting down")
        try:
            self.poweroff()
        except (OSError, subprocess.SubprocessError) as exc:
            said = (getattr(exc, "stderr", None) or "").strip()
            log.warning("the shutdown request failed, trying again in %d s: %s %s", POWER_OFF_AGAIN_S, exc, said)

    def ready_to_power_off(self, now: float) -> bool:
        lost = self.power_lost_at if self.power_lost_at is not None else now
        off = self.power_off_since if self.power_off_since is not None else lost
        grace = float(self.cfg["grace_s"])
        # The power board counts its own backstop from when the outside power actually went,
        # not from when the logger confirmed it: shut down cleanly 30 s before it cuts the power.
        minutes = float(self.cfg.get("auto_shutdown_min") or 0)
        backstop = minutes * 60 - 30 if minutes > 0 else None
        if backstop is not None and now - off >= backstop:
            return True
        if not self.idle.is_set():
            # Still saving the drive (a long one on a slow Pi can take a minute or two): give it
            # longer, up to the power board's backstop.
            return backstop is None and now - lost >= grace + 60
        if now - lost >= grace:
            return True
        tried = self.last_upload.get("at") is not None
        if tried and not self.waiting():
            return True  # everything is on the PC
        if self.waiting_for_wake(now):
            return False  # a sleeping PC was just woken: give it time to answer
        return tried and not self.last_upload.get("found") and now - lost >= 30  # no PC here


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wrangler-logger", description=__doc__.splitlines()[0])
    parser.add_argument("--config", default="/etc/wrangler-logger.json")
    parser.add_argument("--sim", action="store_true", help="record the simulator instead of the truck")
    parser.add_argument("--data-dir", help="override where drives are kept")
    parser.add_argument("--arm-survey", action="store_true",
                        help="run the survey once at the next engine start (park first), then exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    cfg = load_config(args.config)
    if args.data_dir:
        cfg["data_dir"] = args.data_dir
    vehicles.use(cfg.get("vehicle"))
    if args.arm_survey:
        armed = Path(cfg["data_dir"]) / "survey" / SURVEY_ARMED
        armed.parent.mkdir(parents=True, exist_ok=True)
        _write_durable(armed, json.dumps({"armed_at": time.time()}))
        print("Survey session armed: park, start the engine and let it idle. It stops by itself "
              "when the mapping is done or the truck moves.")
        return 0
    open_elm = None
    if args.sim:
        from .simulator import SimulatedTransport

        open_elm = lambda: Elm327(SimulatedTransport())  # noqa: E731
    logger = CarLogger(cfg, open_elm=open_elm)
    # Stopping (shutdown, Ctrl+C) finishes and saves a drive in progress instead of abandoning it.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: logger.quit.set())
    log.info("Wrangler in-Jeep logger %s starting, drives in %s", __version__, logger.store.root)
    logger.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
