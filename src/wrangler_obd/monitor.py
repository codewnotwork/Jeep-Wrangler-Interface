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
"key on, no start" (``battery.no_start``). When the engine stops during the
recording (a stall), the voltage is watched again, so the next start is measured too.

One request that keeps failing while the truck still answers others is left
alone for a while (``Faults``) instead of ending the recording; the report lists it.

Every elapsed time is measured with the monotonic clock. The wall clock only
stamps the rows: on the Pi it can be corrected by hours when it joins the
home WiFi in the middle of a recording.
"""

from __future__ import annotations

import csv
import json
import logging
import os
import statistics
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import battery, checks, drives, durable, economy, extras, itemwatch, pidsearch, report
from .elm327 import GROUP_MAX, DtcReport, Elm327, ElmError
from .pids import PIDS, to_imperial
from .transport import TransportError

SLOW_EVERY = 10      #: slow readings are read on every Nth pass
LATER_TRIES = 20     #: a manufacturer reading that began with an impossible answer: given up after this many more
SLIPS, SLIP_S = 5, 60.0     #: this many failed requests within this time: the drive goes on at the old, slower pace
CALM = 4                    #: ... with the manufacturer readings this many times less often
BUFFER = 40000       #: samples kept in memory for the dashboard
CODE_CHECK_S = 30.0  #: how often the check engine light, code count and pending codes are read
MIN_INTERVAL_S = 0.05
SELF_TEST_S = 600.0         #: Mode 06 and readiness are read again this long after the last time, once stopped...
SELF_TEST_LATEST_S = 900.0  #: ...and at the latest after this long, moving or not
SELF_TEST_RETRY_S = 60.0    #: no answer: try again after this long
GROUP_TRIES, GROUP_RETRY_S = 3, 60.0  #: how often six readings in one request are tried before single ones stay
FAILS_IN_A_ROW = 3          #: a request that fails this often in a row, while others are answered, is left alone...
REST_S = (60.0, 120.0, 300.0, 600.0)  #: ...for this long, longer each time it still fails after that
STALL_FOCUS_S = 20.0        #: this long after the engine stopped only rpm and voltage are read, to catch the next crank
ENGINE_STOPPED_S = 2.0      #: 0 rpm this long: the engine has stopped, not just a missed reading
CODE_REREADS = 5            #: times to try again for codes that could not be read
ITEM_DROPS_MAX = 3          #: the hidden items are left alone after costing the adapter's answer this often in a row

CODES, SELF_TESTS = "codes", "self_tests"  #: names in ``Faults`` for what is not a reading

VOLTAGE_FILE = "voltage.csv"
SELF_TESTS_FILE = "self-tests.jsonl"

log = logging.getLogger(__name__)


class Grouping:
    """Whether this truck's standard readings are asked for six at a time or one by one.

    Tried at the start of a drive on real readings: six in one request are used when all six come back
    whole and sooner than six single requests. One damaged answer could spoil that for a whole drive,
    so it is tried ``GROUP_TRIES`` times, ``GROUP_RETRY_S`` apart, before it stays with single
    requests. A group that fails later is read one by one for a while."""

    def __init__(self) -> None:
        self.suffix: str | None = None  #: None: single requests
        self.tries = 0
        self.next_try = 0.0
        self.failures = 0
        self.faults = Faults()
        self.alone: set[str] = set()    #: readings the truck lists but doesn't give, asked for singly
        self.info: dict = {"readings_per_request": 1, "why": "not tried"}

    @property
    def on(self) -> bool:
        return self.suffix is not None

    def due(self, t: float) -> bool:
        return not self.on and self.tries < GROUP_TRIES and t >= self.next_try

    def test(self, elm: Elm327, keys: list[str], t: float) -> None:
        self.tries += 1
        self.next_try = t + GROUP_RETRY_S
        keys = keys[:GROUP_MAX]
        self.info = {"readings_per_request": 1, "tested_at_s": round(t, 1), "tested_with": list(keys)}
        try:
            self._test(elm, keys)
        except (ElmError, TransportError) as exc:
            self.info["why"] = str(exc)
            raise

    def _test(self, elm: Elm327, keys: list[str]) -> None:
        began = time.monotonic()
        answered = [k for k in keys if elm.read_pid(k) is not None]
        single_s = time.monotonic() - began
        self.info["single_ms"] = round(single_s * 1000)
        if len(answered) < len(keys):
            self.info["why"] = "not every reading of the test answered on its own"
            return
        for suffix in ("1", ""):  # with and without telling the adapter to wait for just one reply
            began = time.monotonic()
            try:
                got = elm.read_group(keys, suffix)
            except ElmError as exc:
                self.info["why"] = str(exc)
                continue
            except TransportError:
                self.tries = GROUP_TRIES  # it silenced the adapter, which costs seconds: not again
                raise
            group_s = time.monotonic() - began
            self.info["group_ms"] = round(group_s * 1000)
            missing = [k for k in keys if got.get(k) is None]
            if missing:
                self.info["why"] = f"the grouped answer left out {', '.join(missing)}"
            elif group_s >= single_s:
                self.info["why"] = "the grouped request was not faster"
            else:
                self.suffix = suffix
                self.info.update(readings_per_request=len(keys), why="the grouped answer was whole and faster")
                return

    def usable(self, group: list[str], t: float) -> bool:
        return self.on and len(group) > 1 and not self.faults.resting(" ".join(group), t)

    def ok(self, group: list[str]) -> None:
        self.faults.ok(" ".join(group))

    def failed(self, group: list[str], t: float, exc: BaseException) -> None:
        self.failures += 1
        # One that silences the adapter costs seconds each time: read these one by one at once.
        self.faults.failed(" ".join(group), t, exc, at_once=isinstance(exc, TransportError))
        self.info["last_failure"] = {"at_s": round(t, 1), "error": str(exc)[:200]}


class Faults:
    """Requests that fail while the truck answers others. After a few failures in a row one rests for
    a while, so a single bad item costs neither the recording nor much of its time."""

    def __init__(self) -> None:
        self._seen: dict[str, dict] = {}

    def failed(self, key: str, t: float, exc: BaseException, at_once: bool = False) -> None:
        f = self._seen.setdefault(key, {"failures": 0, "row": 0, "rests": 0, "until": 0.0, "first_s": round(t, 1)})
        f["failures"] += 1
        f["row"] += 1
        f["last_s"], f["error"] = round(t, 1), str(exc)
        if at_once or f["row"] >= FAILS_IN_A_ROW:
            f["until"] = t + REST_S[min(f["rests"], len(REST_S) - 1)]
            f["rests"] += 1

    def ok(self, key: str) -> None:
        f = self._seen.get(key)
        if f is not None:
            f["row"] = f["rests"] = 0

    def resting(self, key: str, t: float) -> bool:
        f = self._seen.get(key)
        return f is not None and t < f["until"]

    def summary(self, names: dict[str, str]) -> list[dict]:
        return [{"key": k, "name": names.get(k, k), **{x: f[x] for x in ("failures", "first_s", "last_s", "error")}}
                for k, f in self._seen.items()]


class Monitor:
    def __init__(self, elm: Elm327, out: Path, notes: str = "", speed_factor: float = 1.0,
                 tires: dict | None = None, sync_every_s: float | None = None,
                 crank_focus: bool = False, items: "itemwatch.ItemWatch | None" = None,
                 search: "pidsearch.PidSearch | None" = None,
                 live=None, ride_through_s: float = 0.0, drive_ride_through_s: float = 0.0,
                 recover: "Callable[[Elm327], None] | None" = None,
                 engine_on_rpm: float = battery.RUNNING_RPM) -> None:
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
        #: From key on until the engine runs, the dip while cranking can make the adapter
        #: answer with CAN ERROR, reset itself, or drop off USB. For this many seconds such a
        #: failure is a missed reading, not the end of the recording (0: off, as in the app).
        self.ride_through_s = ride_through_s
        #: The same with the engine running: one garbled or missing answer must not split a drive.
        self.drive_ride_through_s = drive_ride_through_s
        #: Sets the adapter up again during a ride-through (the logger reopens USB too);
        #: None: ``Elm327.reinit`` on the same connection.
        self.recover = recover
        self._lost_at: float | None = None   #: first missed reading of the current gap
        self._failed_at = 0.0                #: when that reading failed (a timeout takes seconds itself)
        self._misses = 0
        self._item_drops = 0
        #: Requests that fail while the truck answers others.
        self.faults = Faults()
        #: Six standard readings in one request, where the truck takes it.
        self.grouping = Grouping()
        self._slips: deque[float] = deque(maxlen=SLIPS)
        #: When requests began to fail so often that this drive went back to the slower pace; None: it didn't.
        self.calm_at: float | None = None
        #: Manufacturer readings with only impossible answers so far, and how many more tries each gets.
        self._later: dict[str, int] = {}
        self._woke: dict[int, float] = {}  #: when each module was last sent tester present
        #: The request that silenced the adapter: counted against it once the truck answers again.
        self._suspect: tuple[str, float, BaseException] | None = None
        #: When the truck stopped answering for good (a key off looks like this too).
        self.contact_lost_at: float | None = None
        #: When the engine stopped during the recording, while a new start is watched for.
        self._stopped_at: float | None = None
        #: Each gap in contact during the crank: {"from_s", "to_s"} (to_s None if it never came back).
        self.crank_gaps: list[dict] = []
        #: The same for gaps with the engine running.
        self.contact_gaps: list[dict] = []
        #: Hidden data items read a few per pass into items.csv, for the PC to decode (``itemwatch.py``).
        #: The in-Jeep logger sets this; the app's own recordings leave it off.
        self.items = items
        self.item_summary: dict | None = None
        #: Published PIDs tried on this car, a few per pass (``pidsearch.py``). Set by the in-car logger.
        self.search = search
        self.search_summary: dict | None = None
        self._search_drops = 0
        self.start_info: dict | None = None
        self.phase = "starting"
        self.samples: deque[tuple[float, dict[str, float]]] = deque(maxlen=BUFFER)
        self.markers: list[dict] = []
        #: Every 30 s check (check engine light, code count, pending codes), and each change seen.
        self.code_checks = 0
        self.code_events: list[dict] = []
        self._code_state: tuple | None = None
        self._unread_event: dict | None = None  #: a change whose codes could not be read yet
        self._rereads = 0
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
        #: At or above this the logger counts the engine as on.
        self.engine_on_rpm = engine_on_rpm
        #: On the recording's clock: the newest sample, the newest one with the engine on, and the
        #: first one after that with it off (None while it is on). See ``engine_off_for_s``.
        self._last_t = 0.0
        self._first_t: float | None = None
        self.engine_on_at: float | None = None
        self._off_since: float | None = None
        self._ready_at: float | None = None
        self.catalog: list[dict] = []
        self.error: str | None = None
        #: Set when the logger's own code failed, not the truck or the adapter.
        self.fault: BaseException | None = None
        #: The error that cut the recording off when the truck stopped answering (key off,
        #: cable out), for the logger to tell those apart. None otherwise.
        self.lost_contact: BaseException | None = None
        self._t0 = time.monotonic()
        self._length: float | None = None     #: seconds, once finished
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

    def clock(self) -> float:
        """Seconds since the recording began. Not affected by a correction of the Pi's clock."""
        return time.monotonic() - self._t0

    @property
    def recorded_s(self) -> float:
        """From the first sample to the last, however many of them are still in memory."""
        return 0.0 if self._first_t is None else self._last_t - self._first_t

    @property
    def engine_off_for_s(self) -> float:
        """How long the samples have shown the engine off. Only samples count: a pause (the start-up
        read, a Mode 06 read during the drive, a gap in contact) says nothing about the engine."""
        since = self._off_since
        return 0.0 if since is None else self._last_t - since

    def last_readings(self) -> dict[str, float]:
        """The newest value of each reading in the last 10 s of the recording.

        Once the engine has been off for a couple of seconds, only what was read since it stopped:
        rpm is read alone then, and a speed from before would look like a truck still moving."""
        since = self._off_since if self.engine_off_for_s >= ENGINE_STOPPED_S else None
        last: dict[str, float] = {}
        for t, values in self.window(10):
            if since is None or t >= since:
                last.update(values)
        return last

    @property
    def ready_to_crank(self) -> bool:
        """Codes and readiness are read and the voltage is being watched: safe to start the engine."""
        return self.phase == "recording" and self.crank.watching and self._stopped_at is None and self.count > 0

    def add_marker(self, text: str) -> dict:
        marker = {"t": round(self.clock(), 1), "text": text.strip()[:200] or "Marker"}
        with self._lock:
            self.markers.append(marker)
        return marker

    # -- the loop --------------------------------------------------------------

    def _setup(self) -> tuple[list[str], list[str], list[extras.Extra]]:
        supported = self._ask(self._supported)
        keys = [k for k in PIDS if PIDS[k].pid in supported]
        fast = [k for k in keys if k not in report.SLOW_PIDS]
        slow = [k for k in keys if k in report.SLOW_PIDS]
        self.phase = "reading"
        later: list[str] = []
        manufacturer = extras.probe(self.elm, ask=self._ask, later=later)
        # Save the one-shot data now, so a dropped connection later can't lose it.
        self.start_info = report.read_vehicle(self.elm, manufacturer, ask=self._ask)
        rpm = (self.start_info.get("snapshot") or {}).get("rpm")
        if rpm is not None and rpm.value > battery.RUNNING_RPM:
            self.engine_ran = True
        answered = {x["key"] for x in manufacturer} | set(later)
        self._later = {k: LATER_TRIES for k in later if k not in {x["key"] for x in manufacturer}}
        found = [e for e in extras.active() if e.key in answered]
        self.catalog = [{"key": k, "name": PIDS[k].name, "unit": PIDS[k].unit} for k in keys]
        self.catalog += [{"key": f"x_{e.key}", "name": f"{e.name} (unconfirmed)", "unit": e.unit} for e in found]
        dtcs, status = self.start_info.get("dtcs"), self.start_info.get("status")
        if status is not None:
            pending = None if dtcs is None or dtcs.pending is None else tuple(dtcs.pending)
            self._code_state = (status.get("mil_on"), status.get("dtc_count"), pending)
        self._ready_at = self.clock()
        self.phase = "recording"
        return fast, slow, found

    def _supported(self) -> set[int]:
        supported = self.elm.supported_pids()
        if PIDS["rpm"].pid not in supported:  # nothing, or only what the transmission computer has
            raise ElmError("the truck did not say which readings it has")
        return supported

    def _ask(self, read: Callable):
        """One item of the start-up read, asked again when starting the engine interrupts it.

        Someone may crank before the codes are read. While the truck does not answer at all, the
        item waits (up to the ride-through time); an item that fails while the truck does answer
        is tried ``FAILS_IN_A_ROW`` times and is then left out (``ElmError``), also when it is one
        that never gets any reply (the adapter goes silent, and answers again once set up)."""
        failed = 0
        while True:
            tick = self.clock()
            try:
                self._trace_voltage()
                value = read()
            except (ElmError, TransportError) as exc:
                if not self._ride_limit():
                    raise
                if isinstance(exc, TransportError) or not self._truck_answers():
                    if not self._ride_through(exc, tick):
                        raise TransportError(str(exc)) from exc  # the truck is gone, not just this item
                    if not self._truck_answers():
                        continue
                if self._lost_at is not None:
                    self._back_in_contact(self.clock())
                failed += 1
                if failed >= FAILS_IN_A_ROW:
                    raise ElmError(str(exc)) from exc
                continue
            if self._lost_at is not None:
                self._back_in_contact(self.clock())
            return value

    def _truck_answers(self) -> bool:
        try:
            rpm = self.elm.read_pid("rpm")
        except (ElmError, TransportError):
            return False
        if rpm is not None and rpm.value > battery.RUNNING_RPM:
            self.engine_ran = True
        return rpm is not None

    def _read_extras(self, found: list[extras.Extra]) -> dict[str, float]:
        """The manufacturer readings in ``found`` that answer. One that fails is noted and passed over."""
        values: dict[str, float] = {}
        now = self.clock()
        found = [e for e in found if not self.faults.resting(f"x_{e.key}", now) and self._later.get(e.key, 1) > 0]
        for module, reply in extras.modules(found):
            todo = [e for e in found if (e.module, e.reply) == (module, reply)]
            while todo:
                e, failed = todo[0], None
                try:
                    with self.elm.ecu(module, reply):
                        if now - self._woke.get(module, float("-inf")) > extras.WAKE_EVERY_S:
                            extras.wake(self.elm)
                            self._woke[module] = now
                        while todo:
                            e = todo.pop(0)
                            data = self.elm.read_data(e.service, e.ident)
                            value = e.decode(data) if data is not None else None
                            if value is not None:
                                values[f"x_{e.key}"] = value
                                self._later.pop(e.key, None)
                            elif e.key in self._later:
                                self._later[e.key] -= 1
                            self.faults.ok(f"x_{e.key}")
                except ElmError as exc:
                    failed = exc
                    if todo and todo[0] is e:
                        todo.pop(0)  # the module itself was refused
                except TransportError as exc:
                    self._suspect = (f"x_{e.key}", now, exc)
                    raise
                if failed is not None:
                    self._request_failed(f"x_{e.key}", now, failed)
        return values

    def _read_standard(self, wanted: list[str], tick: float) -> dict[str, float]:
        """The standard readings, engine speed first: while that answers the truck is there, and any
        other one that fails is only left out of this pass."""
        values: dict[str, float] = {}
        keys = [k for k in sorted(wanted, key=lambda k: k != "rpm") if not self.faults.resting(k, tick)]
        if len(keys) > 1 and self.crank.done and self.grouping.due(tick):
            self.grouping.test(self.elm, keys, tick)
        left_out: dict[str, list[str]] = {}
        if self.grouping.on and len(keys) > 1:
            keys = self._read_grouped(keys, values, tick, left_out)
        for key in keys:
            if key != "rpm" and self.faults.resting(key, tick):
                continue  # rpm answered just now, which made the last failure this one's own
            try:
                reading = self.elm.read_pid(key)
            except ElmError as exc:
                if key == "rpm":
                    raise
                self._request_failed(key, tick, exc)
                continue
            except TransportError as exc:
                if key != "rpm":
                    self._suspect = (key, tick, exc)
                raise
            if key in left_out:
                if reading is None:
                    self.grouping.alone.add(key)  # it isn't the group's fault
                else:
                    self.grouping.failed(left_out[key], tick, ElmError(f"the answer left out {key}"))
            if reading is not None:
                values[key] = reading.value
                if key == "rpm":
                    self._engine_speed_answered(tick)
            self.faults.ok(key)
        return values

    def _read_grouped(self, keys: list[str], values: dict[str, float], tick: float,
                      left_out: dict[str, list[str]]) -> list[str]:
        """Read ``keys`` six to a request into ``values``. Returns the ones still to be asked for
        singly; ``left_out`` gets those a whole answer didn't have, with their group."""
        left = [k for k in keys if k in self.grouping.alone]
        keys = [k for k in keys if k not in self.grouping.alone]
        for i in range(0, len(keys), GROUP_MAX):
            group = keys[i : i + GROUP_MAX]
            if not self.grouping.usable(group, tick):
                left += group
                continue
            try:
                got = self.elm.read_group(group, self.grouping.suffix)
            except ElmError as exc:
                if group[0] == "rpm":
                    # Whether the truck is there at all is for a single rpm request to say, first.
                    if not self._truck_answers():
                        raise
                self.grouping.failed(group, tick, exc)
                self._slip(tick)
                left += group
                continue
            except TransportError as exc:
                self.grouping.failed(group, tick, exc)
                raise
            missing = [k for k in group if k not in got]
            if missing:
                # Bytes lost on the way can look like this too, so none of it counts.
                left += group
                left_out.update(dict.fromkeys(missing, group))
                continue
            self.grouping.ok(group)
            for key, reading in got.items():
                if reading is not None:
                    values[key] = reading.value
                self.faults.ok(key)
            if "rpm" in values and group[0] == "rpm":
                self._engine_speed_answered(tick)
        return sorted(left, key=lambda k: k != "rpm")

    def _engine_speed_answered(self, tick: float) -> None:
        if self._lost_at is not None:
            self._back_in_contact(tick)  # before the crank watch sees the engine run
        if self._suspect is not None:
            key, t, exc = self._suspect
            self._suspect = None
            self.faults.failed(key, t, exc)

    def _request_failed(self, key: str, t: float, exc: ElmError) -> None:
        """One request got an error: note it if the truck still answers, else pass the error on."""
        if not self._truck_answers():
            raise exc
        self.faults.failed(key, t, exc)
        self._slip(t)

    def _slip(self, t: float) -> None:
        """A request failed while the truck answers. Several in a short time: ask for less, more slowly."""
        self._slips.append(t)
        if self.calm_at is None and len(self._slips) == SLIPS and t - self._slips[0] <= SLIP_S:
            self.calm_at = t
            self.elm.count_frames = False
            log.warning("%d requests failed within %.0f s: back to the slower pace", SLIPS, SLIP_S)

    def _extras_due(self, found: list[extras.Extra]) -> list[extras.Extra]:
        if self.calm_at is None:
            return extras.due(found, self.count)
        return extras.due(found, self.count // CALM) if self.count % CALM == 0 else []

    def _crank_only(self, tick: float) -> bool:
        """Read just rpm and the voltage now, so that the second or two of a crank is sampled densely."""
        if not self.crank.watching or self.count == 0:
            return False
        if self._stopped_at is not None:
            return tick - self._stopped_at < STALL_FOCUS_S
        return self.crank_focus

    def _items_failed(self, exc: Exception) -> None:
        """The hidden-item watch hit a fault of its own: stop it, say why, and keep logging the drive."""
        items, self.items = self.items, None
        try:
            summary = items.finish()
        except Exception:  # noqa: BLE001 - the reason below is what matters
            summary = {}
        self.item_summary = {**summary, "error": repr(exc)}

    def _search_failed(self, exc: Exception) -> None:
        """The same for the PID search."""
        search, self.search = self.search, None
        try:
            summary = search.finish()
        except Exception:  # noqa: BLE001 - the reason below is what matters
            summary = {}
        self.search_summary = {**summary, "error": repr(exc)}

    def _run(self) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        try:
            fast, slow, found = self._setup()
            columns = [c["key"] for c in self.catalog]
            with open(self.out / "log.csv", "w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(["timestamp", "elapsed_s"] + [f"{c['key']} ({c['unit']})" for c in self.catalog])
                last_sync = 0.0
                last_codes = self.clock()
                if self.items is not None:
                    try:
                        self.items.start(self.out)
                    except Exception as exc:  # the drive is logged without them
                        self._items_failed(exc)
                if self.search is not None:
                    try:
                        self.search.start(self.out)
                    except Exception as exc:
                        self._search_failed(exc)
                self.elm.fast = True
                self._self_test_due = self.clock() + SELF_TEST_S
                while not self._stop.is_set():
                    if self.elm.lost_settings:
                        self._set_up_again()
                    tick, wall = self.clock(), time.time()
                    full_pass = self.count % SLOW_EVERY == 0
                    wanted = fast + (slow if full_pass else [])
                    focus = self._crank_only(tick)
                    first_start = self.crank.watching and self._stopped_at is None
                    if (focus or (first_start and not full_pass)) and "rpm" in fast:
                        # Still watching means the engine hasn't run yet (key on, engine off):
                        # read rpm and voltage as fast as possible
                        # so the dip while cranking isn't missed.
                        wanted = ["rpm"]
                    try:
                        values = self._read_standard(wanted, tick)
                        reading_now = [] if focus else self._extras_due(found)
                        if reading_now:
                            values.update(self._read_extras(reading_now))
                        if self._lost_at is not None:
                            self._back_in_contact(tick)
                        if self.crank.done and values.get("rpm", battery.RUNNING_RPM) <= battery.STOPPED_RPM:
                            self.crank.again(tick)  # the engine stopped: a start from here on is measured too
                            self._stopped_at = tick
                        if self.crank.watching:
                            self._watch_crank(tick, values.get("rpm"))
                            if self.crank.done:
                                self._stopped_at = None
                        # Rounded once here, so the time a browser sends back as "since" matches exactly.
                        t = round(tick, 3)
                        self._note_engine(t, values.get("rpm"))
                        if self._first_t is None:
                            self._first_t = t
                        with self._lock:
                            self.samples.append((t, values))
                        stamp = datetime.fromtimestamp(wall, tz=timezone.utc).isoformat(timespec="milliseconds")
                        writer.writerow([stamp, f"{t:.3f}"]
                                        + [f"{values[k]:.3f}" if k in values else "" for k in columns])
                        self.count += 1
                        if self.count % 20 == 0:
                            fh.flush()
                            if self.items is not None:
                                self.items.flush()
                            if self.search is not None:
                                self.search.flush()
                        if self.sync_every_s and tick - last_sync >= self.sync_every_s:
                            last_sync = tick
                            fh.flush()
                            os.fsync(fh.fileno())
                            if self.items is not None:
                                self.items.flush(to_disk=True)
                            if self.search is not None:
                                self.search.flush(to_disk=True)
                        # This pass is on the card. What follows is extra: losing the adapter in it
                        # is a gap like any other.
                        if self.crank.done or (self._stopped_at is not None and not focus):
                            self._read_items(t)
                            self._search_pids(t, values.get("speed"))
                            self._answer_live()
                            if tick - last_codes >= CODE_CHECK_S:
                                last_codes = tick
                                self._check_codes(t)
                            if t >= self._self_test_due:
                                self._read_self_tests(t, values.get("speed"))
                    except (ElmError, TransportError) as exc:
                        if not self._ride_through(exc, tick):
                            raise
                        continue
                    spare = MIN_INTERVAL_S - (self.clock() - tick)
                    if spare > 0:
                        self._stop.wait(spare)
        except (ElmError, TransportError) as exc:
            self.lost_contact = exc
            self.error = f"Lost contact with the truck: {exc}"
        except Exception as exc:  # surface anything unexpected on the page
            self.fault = exc
            self.error = f"Monitoring stopped: {exc!r}"
        finally:
            self.elm.fast = False
            self.saving = True
            notes = getattr(self.elm, "journal", None)
            if notes is not None:
                # What follows in the journal is the read at the end of the recording, not the drive.
                notes.event("logger", what="saving", elapsed=round(self.clock(), 3))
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
            if self.search is not None:
                try:
                    self.search_summary = self.search.finish()
                except Exception as exc:
                    self.search_summary = {"error": repr(exc)}
            try:
                self._save()
            except Exception as exc:
                self.fault = self.fault or exc
                self.error = self.error or f"The log was saved but the report could not be written: {exc!r}"
            self.saving = False
            self._length = self.clock()
            self.finished = time.time()

    def _note_engine(self, t: float, rpm: float | None) -> None:
        rpm = rpm or 0
        if rpm > battery.RUNNING_RPM:
            self.engine_ran = True
        self._last_t = t
        if rpm >= self.engine_on_rpm:
            self.engine_on_at, self._off_since = t, None
        elif self._off_since is None:
            self._off_since = t

    def _read_items(self, t: float) -> None:
        """A few hidden items, stamped with this pass's time so the PC can pair them with this
        pass's readings. Not while the battery is watched for the crank."""
        if self.items is None:
            return
        try:
            self.items.read_some(self.elm, t)
            self._item_drops = 0
        except TransportError as exc:
            self._item_drops += 1
            if self._item_drops >= ITEM_DROPS_MAX:
                self._items_failed(exc)  # one of them keeps silencing the adapter: the drive matters more
            raise
        except Exception as exc:  # a fault in the item watch must not end the drive
            self._items_failed(exc)

    def _search_pids(self, t: float, speed: float | None) -> None:
        """A few published PIDs this car has not been asked for yet, under the same rules as the hidden items."""
        if self.search is None:
            return
        try:
            self.search.read_some(self.elm, t, speed)
            self._search_drops = 0
        except TransportError as exc:
            self._search_drops += 1
            if self._search_drops >= ITEM_DROPS_MAX:
                self._search_failed(exc)
            raise
        except Exception as exc:  # a fault in the search must not end the drive
            self._search_failed(exc)

    def _answer_live(self) -> None:
        """Live questions from the PC, slotted in between passes."""
        if self.live is None:
            return
        try:
            self.live.answer_some(self.elm)
        except TransportError:
            raise
        except Exception as exc:  # a fault here must not end the drive
            log.warning("live question failed: %r", exc)

    def _check_codes(self, t: float) -> None:
        """Check engine light, code count and pending codes; on any change, every code and the freeze frame."""
        if self.faults.resting(CODES, t):
            return
        try:
            self._check_codes_now(t)
        except TransportError as exc:
            self._suspect = (CODES, t, exc)
            raise
        self.faults.ok(CODES)

    def _check_codes_now(self, t: float) -> None:
        try:
            status = self.elm.monitor_status()
        except ElmError:
            return  # no answer this time: try again at the next check
        if status is None:
            return
        try:
            pending = self.elm.pending_dtcs()
        except ElmError:
            pending = None  # not read is not "none": compare with the last list that was read
        self.code_checks += 1
        before = self._code_state
        known = before[2] if pending is None and before is not None else pending
        state = (status.get("mil_on"), status.get("dtc_count"), None if known is None else tuple(known))
        changed = before is not None and (state[:2] != before[:2] or (before[2] is not None and state[2] != before[2]))
        first = self._codes_csv is None
        if first:
            self._codes_csv = open(self.out / "codes.csv", "w", newline="", encoding="utf-8")
            csv.writer(self._codes_csv).writerow(["elapsed_s", "mil_on", "dtc_count", "pending", "changed"])
        csv.writer(self._codes_csv).writerow([f"{t:.3f}", int(bool(state[0])), state[1],
                                              "not read" if pending is None else " ".join(pending), int(changed)])
        self._codes_csv.flush()
        if changed:
            event: dict = {"t": round(t, 1), "before": {"mil_on": before[0], "dtc_count": before[1],
                                                        "pending": None if before[2] is None else list(before[2])},
                           "mil_on": state[0], "dtc_count": state[1]}
            self.code_events.append(event)
            self._unread_event, self._rereads = event, 0
        self._code_state = state
        if self._unread_event is not None:
            self._read_event_codes(self._unread_event, t)
        elif not self.code_events and self._rereads < CODE_REREADS:
            self._read_missing_start_codes(t)

    def _code_lists(self) -> tuple[tuple[str, Callable], ...]:
        return (("stored", self.elm.stored_dtcs), ("pending", self.elm.pending_dtcs),
                ("permanent", self.elm.permanent_dtcs))

    def _read_event_codes(self, event: dict, t: float) -> None:
        """Every code and the freeze frame for a change just seen. What could not be read is asked for
        again at the next checks."""
        codes, error = event.setdefault("codes", {}), None
        for name, read in self._code_lists():
            if codes.get(name) is None:
                try:
                    codes[name] = read()
                except ElmError as exc:
                    codes[name], error = None, str(exc)
        if "freeze_frame" not in event:
            try:
                event["freeze_frame"] = report.frame_dict(self.elm.freeze_frame())
            except ElmError as exc:
                error = str(exc)
        if error is None and (codes["stored"] is None or codes["pending"] is None):
            error = "no answer"
        if self._rereads:
            event["codes_read_at_s"] = round(t, 1)
        event.pop("read_error", None)
        if error is not None:
            event["read_error"] = error
        self._rereads += 1
        if error is None or self._rereads > CODE_REREADS:
            self._unread_event = None
        # Kept on the card at once: a stall right after a code sets must not lose it.
        durable.write_text(self.out / "code-events.json", json.dumps(self.code_events, indent=1))

    def _read_missing_start_codes(self, t: float) -> None:
        """Codes that could not be read at the start, read now."""
        dtcs = (self.start_info or {}).get("dtcs")
        if dtcs is None or (dtcs.stored is not None and dtcs.pending is not None):
            return
        self._rereads += 1
        for name, read in self._code_lists()[:2]:
            if getattr(dtcs, name) is None:
                try:
                    setattr(dtcs, name, read())
                except ElmError:
                    continue
                if getattr(dtcs, name) is not None:
                    self.start_info["codes_read_at_s"] = round(t, 1)

    def _read_self_tests(self, t: float, speed: float | None) -> None:
        """Mode 06 and readiness again, if the truck is stopped or it has waited long enough."""
        if self.faults.resting(SELF_TESTS, t):
            return
        late = t >= self._self_test_due + SELF_TEST_LATEST_S - SELF_TEST_S
        if not late and (speed is None or speed > 0):
            return
        self._self_test_due = t + SELF_TEST_RETRY_S  # also when the adapter is lost part way through
        try:
            reading = report.self_test_reading(self.elm, t)
        except ElmError:
            reading = None
        except TransportError as exc:
            self._suspect = (SELF_TESTS, t, exc)
            raise
        if reading is None:
            return
        self.faults.ok(SELF_TESTS)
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
        t = self.clock()
        self._trace(t, None, volts)
        self.crank.feed(t, None, volts, asked=False)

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
            if not self._ride_limit():
                raise
            volts = None
        self._trace(tick, rpm, volts)
        self.crank.feed(tick, rpm, volts)

    # -- riding through a gap in contact ------------------------------------------

    def _awaiting_crank(self) -> bool:
        return self.crank_focus and self.crank.watching

    def _first_start(self) -> bool:
        return self._awaiting_crank() and self._stopped_at is None

    def _ride_limit(self) -> float:
        """Seconds without an answer that don't end the recording: at key on, or once the engine has run."""
        return self.ride_through_s if self._first_start() else self.drive_ride_through_s

    def _ride_through(self, exc: BaseException, tick: float) -> bool:
        """A failed read: count it as missed and carry on, if still in time.

        Returns False when the recording should end as before (riding through is off, or no
        answer for ``_ride_limit``). At key on the adapter's own voltage reading (ATRV) usually
        still works when the truck's computers do not, so the dip is still watched; after two
        misses in a row, or at once if the USB link dropped, the adapter is set up again."""
        limit, cranking = self._ride_limit(), self._awaiting_crank()
        if not limit:
            return False
        if self._lost_at is None:
            self._lost_at, self._failed_at, self._misses = tick, self.clock(), 0
            log.info("no answer%s (%s): carrying on", " while waiting for the start" if cranking else "", exc)
        if self.clock() - self._failed_at >= limit:
            if self._first_start():
                self.crank_gaps.append({"from_s": round(self._lost_at, 1), "to_s": None})
                self.add_marker("lost contact during the crank")
            else:
                self.contact_lost_at = round(self._lost_at, 1)
            return False
        self._misses += 1
        gone = isinstance(exc, TransportError)
        if cranking and not gone:
            # The dip, from the adapter's own voltage reading (without one when USB is gone).
            try:
                volts = self.elm.battery_voltage()
            except ElmError:
                volts = None
            except TransportError:
                gone, volts = True, None
            self._trace(tick, None, volts)
            self.crank.feed(tick, None, volts)
        if gone or self._misses % 2 == 0:
            try:
                (self.recover or (lambda elm: elm.reinit()))(self.elm)
            except (ElmError, TransportError, OSError) as again:
                log.info("adapter not back yet: %s", again)
        self._stop.wait(0.2)
        return not self._stop.is_set()

    def _set_up_again(self) -> None:
        """The adapter said it restarted on its own, so it is on its default settings whatever it
        answered since. (Left alone it stayed on them for the rest of the drive whenever the next
        request happened to be answered.) Not back yet: the next pass tries again."""
        try:
            (self.recover or (lambda elm: elm.reinit()))(self.elm)
            self._woke.clear()
        except (ElmError, TransportError, OSError) as exc:
            log.info("adapter not set up again yet: %s", exc)

    def _back_in_contact(self, tick: float) -> None:
        start, cranking = self._lost_at, self._awaiting_crank()
        self._lost_at = None
        self._woke.clear()
        gap = {"from_s": round(start, 1), "to_s": round(tick, 1)}
        (self.crank_gaps if cranking else self.contact_gaps).append(gap)
        if cranking:
            self.crank.lost(start, tick - start)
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
        duration = self.clock() if self._length is None else self._length
        return {
            "running": self.running, "saving": self.saving, "error": self.error, "phase": self.phase,
            "elapsed": round(duration, 1), "count": self.count,
            "rate": round(self.count / duration, 1) if duration > 0 else 0,
            "catalog": [{**c, "unit": to_imperial(0, c["unit"])[1]} for c in self.catalog],
            "samples": out, "markers": list(self.markers), "code_events": list(self.code_events),
            "folder": self.out.name,
        }

    # -- saving ----------------------------------------------------------------

    def _whole_log(self) -> list[tuple[float, dict[str, float]]]:
        """Every sample of the recording: a long one no longer fits in the buffer, so from log.csv."""
        data = self.window()
        if self.count > len(data):
            try:
                whole = drives.read_log(self.out / "log.csv")
            except (OSError, ValueError, csv.Error) as exc:
                log.warning("log.csv could not be read back, the report covers its last part only: %r", exc)
            else:
                data = whole if len(whole) > len(data) else data
        return data

    def _sampling(self, data: list[tuple[float, dict[str, float]]]) -> dict:
        """How the standard readings were asked for, and how often a row was written."""
        steps = [b - a for (a, v), (b, _) in zip(data, data[1:]) if v.get("rpm", 0) >= battery.RUNNING_RPM and b > a]
        middle = statistics.median(steps) if steps else None
        slower = {} if self.calm_at is None else {"slowed_at_s": round(self.calm_at, 1)}
        return {**self.grouping.info, "group_failures": self.grouping.failures, **slower,
                "frames_counted": self.elm.counted, "frames_cut": self.elm.count_misses,
                "rows_per_s": round(self.count / self.recorded_s, 2) if self.recorded_s > 0 else None,
                "median_row_s_running": None if middle is None else round(middle, 3)}

    def _save(self) -> None:
        data = self._whole_log()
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
            info = _filled_in(info, self.start_info)
        if info is None:
            doc = report.offline_report(summary, "log.csv", notes=self.notes, fuel_economy=mpg)
            doc["data_source"] = report.data_source(self.elm)
        else:
            if not info.get("snapshot") and self.start_info and self.start_info.get("snapshot"):
                info = {**info, "snapshot": self.start_info["snapshot"]}
            doc = report.assemble_report(info, summary, "log.csv", notes=self.notes, fuel_economy=mpg)
            late = info.get("codes_read_at_s")
            doc["vehicle_data_read_at"] = (f"{info.get('read_at')} ({when})"
                                           + (f"; codes read again at {late} s" if late else ""))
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
        doc["sampling"] = self._sampling(data)
        if self.tires:
            doc["tire_correction"] = {**self.tires, "speed_factor": round(self.speed_factor, 4)}
        doc["code_checks"] = {"every_s": CODE_CHECK_S, "checks": self.code_checks, "changes": self.code_events}
        doc["drive"] = drives.drive_summary(data, self.speed_factor)
        if self.crank.watching:
            self.crank.finish(data[-1][0] if data else 0.0)  # recording ended mid-crank or with the engine off
        doc["cranking"] = self.crank.result
        if self.crank.result and (
                self._ready_at is None or self.crank.first_start()[-1]["at_s"] < self._ready_at + 0.05):  # rounded to 0.1
            doc["cranking"] = {**self.crank.result, "before_ready": True}
        if self.crank_gaps:
            doc["crank_contact_gaps"] = list(self.crank_gaps)
        if self.contact_gaps:
            doc["contact_gaps"] = list(self.contact_gaps)
        if self.contact_lost_at is not None:
            doc["contact_lost_at_s"] = self.contact_lost_at
        failed = self.faults.summary({**{c["key"]: c["name"] for c in self.catalog},
                                      CODES: "Check engine light and codes", SELF_TESTS: "On-board tests (Mode 06)"})
        if failed:
            doc["readings_failed"] = failed
        doc["drive"]["cranking_min_v"] = (self.crank.result or {}).get("cranking_min_v")
        checks.add_to_report(doc, data, self.speed_factor)
        if self.self_tests:
            report.add_self_tests(doc, self.self_tests, SELF_TEST_S, self.start_info, end_read)
        if self.crank_focus and not self.engine_ran:
            doc["key_on_no_start"] = battery.no_start(self.voltage_trace)
        if self.item_summary is not None:
            doc["item_watch"] = self.item_summary
        if self.search_summary is not None:
            doc["pid_search"] = self.search_summary
        doc["markers"] = list(self.markers)
        doc["segments_between_markers"] = report.segments_between(data, self.markers, self.speed_factor)
        durable.write_text(self.out / "report.json", report.to_json(doc))
        durable.write_text(self.out / "report.md", report.to_markdown(doc))
        durable.write_text(self.out / "markers.json", json.dumps(self.markers, indent=2))


def _filled_in(end: dict, start: dict) -> dict:
    """What was read at the end of the recording, with what that read missed from the start."""
    out = {k: (v if v not in (None, {}, []) else start.get(k)) for k, v in end.items()}
    last, first = end.get("dtcs"), start.get("dtcs")
    if last is not None and first is not None:
        out["dtcs"] = DtcReport(*(getattr(first if getattr(last, name) is None else last, name)
                                  for name in ("stored", "pending", "permanent")), mil_on=last.mil_on)
    out["not_read"] = [name for name in end.get("not_read", ()) if name in start.get("not_read", ())]
    return out
