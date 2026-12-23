"""Record everything: poll every reading the truck supports and keep it.

A ``Monitor`` runs in a background thread. Each pass reads the fast-moving
readings; every few passes it also reads the slow ones and the
Chrysler-specific extras that answered. Samples go to ``log.csv`` (metric)
and to an in-memory buffer the dashboard draws from. Every 30 seconds it
also asks for the check engine light, the code count and the pending codes,
and when any of them changes it reads every code and the freeze frame right
away (``codes.csv``, and ``code_events`` in the report). On stop it writes
the report (Markdown + JSON) for a person or an LLM. It collects and tidies;
it does not judge (see ``report.py``).

Codes, readiness monitors, Mode 06 results and the protocol are read
first, before recording starts, so a connection that drops later (key
off, cable pulled) cannot lose them. Readiness and Mode 06 (misfire counts
included) are read again about every 10 minutes during the recording, at a
stop when there is one (``self-tests.jsonl``), and everything once more at the
end when the truck still answers: a JK goes quiet at key off, so usually it
does not.

A recording begun at key on also keeps every voltage reading taken until the
engine runs (``voltage.csv``), and one whose engine never ran is reported as
"key on, no start" (``battery.no_start``).
"""

from __future__ import annotations

import csv
import json
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import battery, checks, drives, economy, extras, itemwatch, report
from .elm327 import Elm327, ElmError
from .pids import PIDS, to_imperial
from .transport import TransportError

SLOW_EVERY = 10      #: slow readings are read on every Nth pass
EXTRAS_EVERY = 20    #: manufacturer extras: the usual pass interval (each one sets its own, ``Extra.every``)
BUFFER = 40000       #: samples kept in memory for the dashboard
CODE_CHECK_S = 30.0  #: how often the check engine light, code count and pending codes are read
MIN_INTERVAL_S = 0.05
SELF_TEST_S = 600.0         #: Mode 06 and readiness are read again this long after the last time, once stopped...
SELF_TEST_LATEST_S = 900.0  #: ...and at the latest after this long, moving or not
SELF_TEST_RETRY_S = 60.0    #: no answer: try again after this long

VOLTAGE_FILE = "voltage.csv"
SELF_TESTS_FILE = "self-tests.jsonl"

log = logging.getLogger(__name__)


class Monitor:
    def __init__(self, elm: Elm327, out: Path, notes: str = "", speed_factor: float = 1.0,
                 tires: dict | None = None, sync_every_s: float | None = None,
                 crank_focus: bool = False, items: "itemwatch.ItemWatch | None" = None,
                 live=None, ride_through_s: float = 0.0,
                 recover: "Callable[[Elm327], None] | None" = None) -> None:
        self.elm, self.out, self.notes, self.speed_factor = elm, Path(out), notes, speed_factor
        #: Live questions from the PC (``live.Mailbox``), answered between passes; None on the PC app.
        self.live = live
        #: When set, the log is forced onto the disk this often (the in-Jeep logger,
        #: where power can vanish), so a sudden power cut loses only the last few seconds.
        self.sync_every_s = sync_every_s
        #: Tire diameters behind ``speed_factor``, recorded in the report.
        self.tires = tires
        #: Until the engine starts, read only rpm and the voltage, as fast as the adapter allows
        #: (no slow readings, no manufacturer extras after the first pass), so the second or two
        #: of cranking dip is sampled densely. The in-Jeep logger sets this when it starts a
        #: recording at key on.
        self.crank_focus = crank_focus
        #: From ready-to-crank until the engine runs, the dip while cranking can make the adapter
        #: answer with CAN ERROR, reset itself, or drop off USB. For this many seconds such a
        #: failure is a missed reading, not the end of the recording (0: off, as in the app).
        self.ride_through_s = ride_through_s
        #: Sets the adapter up again during a ride-through (the logger reopens USB too);
        #: None: ``Elm327.reinit`` on the same connection.
        self.recover = recover
        self._lost_at: float | None = None   #: first missed reading of the current gap
        self._misses = 0
        #: Each gap in contact during the crank: {"from_s", "to_s"} (to_s None if it never came back).
        self.crank_gaps: list[dict] = []
        #: Hidden data items read a few per pass into items.csv, for the PC to decode (``itemwatch.py``).
        #: The in-Jeep logger sets this; the app's own recordings leave it off.
        self.items = items
        self.item_summary: dict | None = None
        self.start_info: dict | None = None
        self.phase = "starting"
        self.samples: deque[tuple[float, dict[str, float]]] = deque(maxlen=BUFFER)
        self.markers: list[dict] = []
        #: Every 30 s check (check engine light, code count, pending codes), and each change seen.
        self.code_checks = 0
        self.code_events: list[dict] = []
        self._code_state: tuple | None = None
        self._codes_csv = None
        #: Mode 06 and readiness as read again during the recording (``report.self_test_reading``).
        self.self_tests: list[dict] = []
        self._self_test_due = SELF_TEST_S     #: on the recording's clock
        #: (seconds, rpm, volts at the port) from key on until the engine runs, also in voltage.csv.
        self.voltage_trace: list[tuple[float, float | None, float | None]] = []
        self._volts_csv = None
        self._volts_synced = 0.0
        #: The engine was seen running at some point.
        self.engine_ran = False
        self.catalog: list[dict] = []
        self.error: str | None = None
        #: The error that cut the recording off when the truck stopped answering (key off,
        #: cable out), for the logger to tell those apart. None otherwise.
        self.lost_contact: BaseException | None = None
        self.started = time.time()
        self.finished: float | None = None
        self.count = 0
        self.saving = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)
        #: Battery check: watches the voltage dip if the engine is started during the recording.
        self.crank = battery.CrankWatch()

    # -- control -------------------------------------------------------------

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return self.finished is None

    @property
    def ready_to_crank(self) -> bool:
        """Codes and readiness are read and the voltage is being watched: safe to start the engine."""
        return self.phase == "recording" and self.crank.watching and self.count > 0

    def add_marker(self, text: str) -> dict:
        marker = {"t": round(time.time() - self.started, 1), "text": text.strip()[:200] or "Marker"}
        with self._lock:
            self.markers.append(marker)
        return marker

    # -- the loop --------------------------------------------------------------

    def _setup(self) -> tuple[list[str], list[str], list[extras.Extra]]:
        supported = self.elm.supported_pids()
        keys = [k for k in PIDS if PIDS[k].pid in supported]
        fast = [k for k in keys if k not in report.SLOW_PIDS]
        slow = [k for k in keys if k in report.SLOW_PIDS]
        self.phase = "reading"
        self._trace_voltage()
        manufacturer = extras.probe(self.elm)
        # Save the one-shot data now, so a dropped connection later can't lose it.
        self.start_info = report.read_vehicle(self.elm, manufacturer, between=self._trace_voltage)
        answered = {x["key"] for x in manufacturer}
        found = [e for e in extras.active() if e.key in answered]
        self.catalog = [{"key": k, "name": PIDS[k].name, "unit": PIDS[k].unit} for k in keys]
        self.catalog += [{"key": f"x_{e.key}", "name": f"{e.name} (unconfirmed)", "unit": e.unit} for e in found]
        dtcs, status = self.start_info.get("dtcs"), self.start_info.get("status")
        if dtcs is not None and status is not None:
            self._code_state = (status.get("mil_on"), status.get("dtc_count"), tuple(dtcs.pending))
        self.phase = "recording"
        return fast, slow, found

    def _read_extras(self, found: list[extras.Extra]) -> dict[str, float]:
        values: dict[str, float] = {}
        for module, reply in extras.modules(found):
            with self.elm.ecu(module, reply):
                extras.wake(self.elm)
                for e in found:
                    if (e.module, e.reply) == (module, reply):
                        data = self.elm.read_data(e.service, e.ident)
                        value = e.decode(data) if data is not None else None
                        if value is not None:
                            values[f"x_{e.key}"] = value
        return values

    def _items_failed(self, exc: Exception) -> None:
        """The hidden-item watch hit a fault of its own: stop it, say why, and keep logging the drive."""
        items, self.items = self.items, None
        try:
            summary = items.finish()
        except Exception:  # noqa: BLE001 - the reason below is what matters
            summary = {}
        self.item_summary = {**summary, "error": repr(exc)}

    def _run(self) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        try:
            fast, slow, found = self._setup()
            columns = [c["key"] for c in self.catalog]
            with open(self.out / "log.csv", "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(["timestamp", "elapsed_s"] + [f"{c['key']} ({c['unit']})" for c in self.catalog])
                last_sync = 0.0
                last_codes = time.time()
                if self.items is not None:
                    try:
                        self.items.start(self.out)
                    except Exception as exc:  # the drive is logged without them
                        self._items_failed(exc)
                self.elm.fast = True
                self._self_test_due = time.time() - self.started + SELF_TEST_S
                while not self._stop.is_set():
                    tick = time.time()
                    full_pass = self.count % SLOW_EVERY == 0
                    wanted = fast + (slow if full_pass else [])
                    focus = self.crank_focus and self.crank.watching and self.count > 0
                    if self.crank.watching and (not full_pass or focus) and "rpm" in fast:
                        # Still watching means the engine hasn't run yet (key on, engine off):
                        # read rpm and voltage as fast as possible
                        # so the dip while cranking isn't missed.
                        wanted = ["rpm"]
                    try:
                        values = {k: r.value for k, r in self.elm.read_pids(wanted).items()}
                        reading_now = extras.due(found, self.count) if found and not focus else []
                        if reading_now:
                            values.update(self._read_extras(reading_now))
                    except (ElmError, TransportError) as exc:
                        if not self._ride_through(exc, tick):
                            raise
                        continue
                    if self._lost_at is not None:
                        self._back_in_contact(tick)  # before the crank watch sees the engine run
                    if values.get("rpm", 0) > battery.RUNNING_RPM:
                        self.engine_ran = True
                    if self.crank.watching:
                        self._watch_crank(tick, values.get("rpm"))
                    # Rounded once here, so the time a browser sends back as "since" matches exactly.
                    t = round(tick - self.started, 3)
                    if self.items is not None and not self.crank.watching:
                        # A few hidden items, stamped with this pass's time so the PC can pair them
                        # with this pass's readings. Not while the battery is watched for the crank.
                        try:
                            self.items.read_some(self.elm, t)
                        except TransportError:
                            raise  # the adapter is gone: the drive ends as it would anyway
                        except Exception as exc:  # a fault in the item watch must not end the drive
                            self._items_failed(exc)
                    if self.live is not None and not self.crank.watching:
                        try:  # live questions from the PC, slotted in between passes
                            self.live.answer_some(self.elm)
                        except TransportError:
                            raise
                        except Exception as exc:  # a fault here must not end the drive
                            log.warning("live question failed: %r", exc)
                    with self._lock:
                        self.samples.append((t, values))
                    stamp = datetime.fromtimestamp(tick, tz=timezone.utc).isoformat(timespec="milliseconds")
                    writer.writerow([stamp, f"{t:.3f}"] + [f"{values[k]:.3f}" if k in values else "" for k in columns])
                    self.count += 1
                    if self.count % 20 == 0:
                        fh.flush()
                        if self.items is not None:
                            self.items.flush()
                    if self.sync_every_s and tick - last_sync >= self.sync_every_s:
                        last_sync = tick
                        fh.flush()
                        os.fsync(fh.fileno())
                        if self.items is not None:
                            self.items.flush(to_disk=True)
                    if tick - last_codes >= CODE_CHECK_S and not self.crank.watching:
                        last_codes = tick
                        self._check_codes(t)
                    if t >= self._self_test_due and not self.crank.watching:
                        self._read_self_tests(t, values.get("speed"))
                    spare = MIN_INTERVAL_S - (time.time() - tick)
                    if spare > 0:
                        self._stop.wait(spare)
        except (ElmError, TransportError) as exc:
            self.lost_contact = exc
            self.error = f"Lost contact with the truck: {exc}"
        except Exception as exc:  # surface anything unexpected on the page
            self.error = f"Monitoring stopped: {exc!r}"
        finally:
            self.elm.fast = False
            self.saving = True
            if self._codes_csv is not None:
                self._codes_csv.close()
                self._codes_csv = None
            if self._volts_csv is not None:
                self._volts_csv.close()
                self._volts_csv = None
            if self.items is not None:
                try:
                    self.item_summary = self.items.finish()
                except Exception as exc:  # the drive itself still gets saved
                    self.item_summary = {"error": repr(exc)}
            try:
                self._save()
            except Exception as exc:
                self.error = self.error or f"The log was saved but the report could not be written: {exc!r}"
            self.saving = False
            self.finished = time.time()

    def _check_codes(self, t: float) -> None:
        """Check engine light, code count and pending codes; on any change, every code and the freeze frame."""
        try:
            status = self.elm.monitor_status()
            pending = self.elm.pending_dtcs()
        except ElmError:
            return  # no answer this time: try again at the next check
        if status is None:
            return
        self.code_checks += 1
        state = (status.get("mil_on"), status.get("dtc_count"), tuple(pending))
        changed = self._code_state is not None and state != self._code_state
        first = self._codes_csv is None
        if first:
            self._codes_csv = open(self.out / "codes.csv", "w", newline="", encoding="utf-8")
            csv.writer(self._codes_csv).writerow(["elapsed_s", "mil_on", "dtc_count", "pending", "changed"])
        csv.writer(self._codes_csv).writerow([f"{t:.3f}", int(bool(state[0])), state[1], " ".join(pending),
                                              int(changed)])
        self._codes_csv.flush()
        if changed:
            event: dict = {"t": round(t, 1), "before": {"mil_on": self._code_state[0], "dtc_count": self._code_state[1],
                                                        "pending": list(self._code_state[2])},
                           "mil_on": state[0], "dtc_count": state[1]}
            try:
                dtcs = self.elm.read_dtcs()
                event["codes"] = {"stored": dtcs.stored, "pending": dtcs.pending, "permanent": dtcs.permanent}
                event["freeze_frame"] = report.frame_dict(self.elm.freeze_frame())
            except ElmError as exc:
                event["read_error"] = str(exc)
            self.code_events.append(event)
            # Kept on the card at once: a stall right after a code sets must not lose it.
            tmp = self.out / "code-events.json.tmp"
            tmp.write_text(json.dumps(self.code_events, indent=1), encoding="utf-8")
            os.replace(tmp, self.out / "code-events.json")
        self._code_state = state

    def _read_self_tests(self, t: float, speed: float | None) -> None:
        """Mode 06 and readiness again, if the truck is stopped or it has waited long enough."""
        late = t >= self._self_test_due + SELF_TEST_LATEST_S - SELF_TEST_S
        if not late and (speed is None or speed > 0):
            return
        try:
            reading = report.self_test_reading(self.elm, t)
        except ElmError:
            reading = None
        if reading is None:
            self._self_test_due = t + SELF_TEST_RETRY_S
            return
        self._self_test_due = t + SELF_TEST_S
        self.self_tests.append(reading)
        # Onto the card at once: at key off the truck goes quiet, and power can vanish.
        with open(self.out / SELF_TESTS_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(reading) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def _trace_voltage(self) -> None:
        """One voltage reading while the codes are read at key on, before the crank watch begins."""
        if not self.crank_focus:
            return
        try:
            volts = self.elm.battery_voltage()
        except ElmError:
            return
        self._trace(time.time() - self.started, None, volts)

    def _trace(self, t: float, rpm: float | None, volts: float | None) -> None:
        if not self.crank_focus:
            return
        self.voltage_trace.append((t, rpm, volts))
        if self._volts_csv is None:
            self._volts_csv = open(self.out / VOLTAGE_FILE, "w", newline="", encoding="utf-8")
            csv.writer(self._volts_csv).writerow(["elapsed_s", "rpm", "volts_at_port"])
        csv.writer(self._volts_csv).writerow([f"{t:.3f}", "" if rpm is None else f"{rpm:.0f}",
                                              "" if volts is None else f"{volts:.2f}"])
        if len(self.voltage_trace) % 10 == 0:
            self._volts_csv.flush()
            if self.sync_every_s and t - self._volts_synced >= self.sync_every_s:
                self._volts_synced = t
                os.fsync(self._volts_csv.fileno())

    def _watch_crank(self, tick: float, rpm: float | None) -> None:
        try:
            volts = self.elm.battery_voltage()
        except ElmError:
            volts = None
        except TransportError:
            if not self.ready_to_crank or not self.ride_through_s:
                raise
            volts = None
        self._trace(tick - self.started, rpm, volts)
        self.crank.feed(tick - self.started, rpm, volts)

    # -- riding through the crank -----------------------------------------------

    def _ride_through(self, exc: BaseException, tick: float) -> bool:
        """A failed read while ready to crank: count it as missed and carry on, if still in time.

        Returns False when the recording should end as before (not waiting for the crank, or no
        answer for ``ride_through_s``). The adapter's own voltage reading (ATRV) usually still
        works when the truck's computers do not, so the dip is still watched; after two misses
        in a row, or at once if the USB link dropped, the adapter is set up again."""
        if not (self.ride_through_s and self.crank_focus and self.ready_to_crank):
            return False
        if self._lost_at is None:
            self._lost_at, self._misses = tick, 0
            log.info("no answer while cranking (%s): carrying on", exc)
        if tick - self._lost_at >= self.ride_through_s:
            self.crank_gaps.append({"from_s": round(self._lost_at - self.started, 1), "to_s": None})
            self.add_marker("lost contact during the crank")
            return False
        self._misses += 1
        gone = isinstance(exc, TransportError)
        if not gone:
            try:
                self._watch_crank(tick, None)  # the dip, from the adapter's own voltage reading
            except TransportError:
                gone = True
        if gone or self._misses % 2 == 0:
            try:
                (self.recover or (lambda elm: elm.reinit()))(self.elm)
            except (ElmError, TransportError, OSError) as again:
                log.info("adapter not back yet: %s", again)
        self._stop.wait(0.2)
        return not self._stop.is_set()

    def _back_in_contact(self, tick: float) -> None:
        start = self._lost_at
        self._lost_at = None
        gap = {"from_s": round(start - self.started, 1), "to_s": round(tick - self.started, 1)}
        self.crank_gaps.append(gap)
        self.crank.lost(start - self.started, tick - start)
        with self._lock:
            self.markers.append({"t": gap["from_s"],
                                 "text": f"lost contact during the crank ({tick - start:.1f} s)"})
        log.info("answering again after %.1f s", tick - start)

    # -- reading the buffer ---------------------------------------------------

    def window(self, seconds: float | None = None) -> list[tuple[float, dict[str, float]]]:
        with self._lock:
            data = list(self.samples)
        if seconds is None or not data:
            return data
        cutoff = data[-1][0] - seconds
        return [s for s in data if s[0] >= cutoff]

    def display(self, since: float = -1.0, max_points: int = 1500) -> dict:
        """Samples after ``since`` converted to US units, thinned to ``max_points``."""
        units = {c["key"]: c["unit"] for c in self.catalog}
        data = [s for s in self.window() if s[0] > since]
        step = max(1, len(data) // max_points)
        out = []
        for t, values in data[::step]:
            row = {k: round(to_imperial(v, units.get(k, ""))[0], 3) for k, v in values.items()}
            if "speed" in row:
                row["speed"] = round(row["speed"] * self.speed_factor, 3)  # corrected for tire size
            out.append([t, row])
        duration = (self.finished or time.time()) - self.started
        return {
            "running": self.running, "saving": self.saving, "error": self.error, "phase": self.phase,
            "elapsed": round(duration, 1), "count": self.count,
            "rate": round(self.count / duration, 1) if duration > 0 else 0,
            "catalog": [{**c, "unit": to_imperial(0, c["unit"])[1]} for c in self.catalog],
            "samples": out, "markers": list(self.markers), "code_events": list(self.code_events),
            "folder": self.out.name,
        }

    # -- saving ----------------------------------------------------------------

    def _save(self) -> None:
        data = self.window()
        if not data and not self.voltage_trace:
            return
        duration = data[-1][0] - data[0][0] if data else 0.0
        summary = report.summarize_log(data, duration)
        mpg = economy.summarize(data, self.speed_factor)
        info, when, end_read = None, "end of recording", False
        try:
            info = report.read_vehicle(self.elm, (self.start_info or {}).get("manufacturer"))
        except Exception:
            info = None
        if info is None or info.get("status") is None:
            # The truck is gone or not answering (key off, cable out): use what was read at the start.
            info, when = self.start_info, "start of recording (the truck stopped answering before the end)"
        elif self.start_info:
            end_read = bool(info.get("tests"))
            # Fill anything the end read missed from the start read.
            info = {k: (v if v not in (None, {}, []) else self.start_info.get(k)) for k, v in info.items()}
        if info is None:
            doc = report.offline_report(summary, "log.csv", notes=self.notes, fuel_economy=mpg)
        else:
            if not info.get("snapshot") and self.start_info and self.start_info.get("snapshot"):
                info = {**info, "snapshot": self.start_info["snapshot"]}
            doc = report.assemble_report(info, summary, "log.csv", notes=self.notes, fuel_economy=mpg)
            doc["vehicle_data_read_at"] = f"{info.get('read_at')} ({when})"
        if not doc["snapshot"]:
            # Nothing could be read at all: the last recorded values are the next best thing.
            last: dict[str, float] = {}
            for _, values in data:
                last.update(values)
            doc["snapshot"] = {k: {"value": round(v, 2), "unit": report._label(k)[1], "name": report._label(k)[0]}
                               for k, v in last.items()}
            doc["snapshot_source"] = "last recorded values"
        seen = {k for _, values in data for k in values}
        doc["not_reported"] = [{"key": c["key"], "name": c["name"]} for c in self.catalog if c["key"] not in seen]
        if self.tires:
            doc["tire_correction"] = {**self.tires, "speed_factor": round(self.speed_factor, 4)}
        doc["code_checks"] = {"every_s": CODE_CHECK_S, "checks": self.code_checks, "changes": self.code_events}
        doc["drive"] = drives.drive_summary(data, self.speed_factor)
        if self.crank.watching:
            self.crank.finish(data[-1][0] if data else 0.0)  # recording ended mid-crank or with the engine off
        doc["cranking"] = self.crank.result
        if self.crank_gaps:
            doc["crank_contact_gaps"] = list(self.crank_gaps)
        doc["drive"]["cranking_min_v"] = (self.crank.result or {}).get("cranking_min_v")
        checks.add_to_report(doc, data, self.speed_factor)
        if self.self_tests:
            report.add_self_tests(doc, self.self_tests, SELF_TEST_S, self.start_info, end_read)
        if self.crank_focus and not self.engine_ran:
            doc["key_on_no_start"] = battery.no_start(self.voltage_trace)
        if self.item_summary is not None:
            doc["item_watch"] = self.item_summary
        doc["markers"] = list(self.markers)
        doc["segments_between_markers"] = report.segments_between(data, self.markers, self.speed_factor)
        (self.out / "report.json").write_text(report.to_json(doc), encoding="utf-8")
        (self.out / "report.md").write_text(report.to_markdown(doc), encoding="utf-8")
        (self.out / "markers.json").write_text(json.dumps(self.markers, indent=2), encoding="utf-8")
