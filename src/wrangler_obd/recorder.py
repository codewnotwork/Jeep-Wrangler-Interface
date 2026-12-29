"""The recorder: ask the car a list of questions, each at its own pace, and keep every answer.

This is all the Pi has to do in the car. Every request and its reply goes into the journal as
it came (``journal.py``); the PC makes the rows and the report from that (``desk/``). Nothing
is worked out here except what the recorder needs to keep asking sensibly: whether the engine
is running, whether the car still answers, and whether the adapter is still there.

One list (``Recorder.questions``), one loop (``Recorder.run``), one gate. A question is
something to ask and how often, by what the engine is doing:

* ``watch``: key on, engine off, shortly after the key came on or the engine stopped. The
  engine speed and the adapter's voltage reading are asked as fast as they answer, so the
  second or two of a crank is sampled densely.
* ``off``: engine off for longer than that. Everything slows down.
* ``run``: engine running.

A pace of 0 is "every other request" (the pulse), a pace of None is "not in this state". Each
question is asked once at the start whatever its pace, in the order of the list, with the
pulse in between. A question that fails three times in a row rests, longer each time.

Every command passes ``live.check`` before it is sent (``Elm327.gate``): only services that
read, and only adapter settings that cannot turn a read into something else.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from . import cars, live, report
from .elm327 import GROUP_MAX, Elm327, ElmError
from .pids import PIDS
from .transport import TransportError

log = logging.getLogger("wrangler.recorder")

VERSION = 1
WATCH, OFF, RUN = "watch", "off", "run"
MIN_GAP_S = 0.05            #: the same question is not asked again sooner than this
PASS_S = 0.5                #: a reading's ``every`` in the car's file counts in these (a pass of the old logger)
FAILS_IN_A_ROW = 3
REST_S = (30.0, 120.0, 600.0)
WAKE_EVERY_S = 2.0
WATCHED_MAX = 5000
SETTLE_S = 10.0             #: the engine has to have run this long before a reading counts as one the car doesn't give

#: Why a recording ended.
STOPPED, CAR_QUIET, ADAPTER_GONE = "stopped", "the car stopped answering", "the adapter stopped answering"
#: The journal is all this recorder keeps. When it stops (its size limit, a full card, a write that
#: failed), asking on would keep nothing: the recording ends and whoever runs it carries on.
JOURNAL_STOPPED = "the journal stopped"


class LeftOut(ElmError):
    """A whole answer to several readings that has some of them missing."""

    def __init__(self, keys: list[str]) -> None:
        super().__init__(f"the answer left out {', '.join(keys)}")
        self.keys = list(keys)


def pace(watch: float | None, off: float | None, run: float | None) -> dict[str, float | None]:
    return {WATCH: watch, OFF: off, RUN: run}


@dataclass
class Question:
    key: str
    ask: Callable[["Recorder"], object]
    pace: dict[str, float | None]
    once: bool = False              #: asked at the start and never again
    asked_at: float | None = None
    fails: int = 0                  #: in a row
    rests: int = 0
    rest_until: float = 0.0
    done: bool = False
    failing_since: float = 0.0
    gap: tuple[str, ...] = ()       #: readings its answer has been leaving out while the engine is off

    def wanted(self, state: str, now: float) -> bool:
        if self.done or now < self.rest_until:
            return False
        return self.asked_at is None or (not self.once and self.pace.get(state) is not None)

    def overdue(self, state: str, now: float) -> float:
        """Seconds past its time (negative: not yet). Never asked is the most overdue there is."""
        if self.asked_at is None:
            return float("inf")
        return now - self.asked_at - max(self.pace[state] or 0.0, MIN_GAP_S)


@dataclass
class _Module:
    """The manufacturer readings of one module that are asked at one pace."""
    request: int
    reply: int | None
    items: list[tuple[int, int]]                      #: (service, item), each asked once per visit
    fails: dict[tuple[int, int], int] = field(default_factory=dict)
    rest_until: dict[tuple[int, int], float] = field(default_factory=dict)


class Recorder:
    def __init__(self, elm: Elm327, car: cars.Car, notes=None, clock: Callable[[], float] = time.monotonic,
                 engine_on_rpm: float = 300.0, key_off_s: float = 10.0, adapter_gone_s: float = 20.0,
                 crank_watch_s: float = 120.0, recover: Callable[[Elm327], None] | None = None) -> None:
        self.elm, self.car, self.clock = elm, car, clock
        #: The journal (anything with ``event(kind, **fields)``), or None.
        self.notes = notes if notes is not None else elm.journal
        self.engine_on_rpm, self.key_off_s, self.adapter_gone_s = engine_on_rpm, key_off_s, adapter_gone_s
        self.crank_watch_s = crank_watch_s
        #: Sets the adapter up again when it stops answering (the logger reopens USB too).
        self.recover = recover or (lambda e: e.reinit())
        #: Called with "ready", "running" or "engine off" when that changes (the status light).
        self.tell: Callable[[str], None] | None = None
        self.rpm: float | None = None        #: the last engine speed read
        self.speed: float | None = None      #: the last road speed read, km/h; None: not read, or the last try failed
        self.engine_ran = False
        self.ready = False                   #: every start-up question has been asked: fine to crank
        self.asked = 0
        #: (seconds, engine speed, volts at the port) while a start is watched for, so the program
        #: that runs the recorder can tell a key-on with a crank in it from one with nothing in it.
        self.watched: list[tuple[float, float | None, float]] = []
        self._began = self._watch_from = self._heard = clock()
        self._run_from: float | None = None  #: since when the engine has been running
        self._adapter_lost: float | None = None
        self._woke: dict[int, float] = {}
        self._pulse_owed: list[Question] = []
        self._suffix = "1"
        self.questions: list[Question] = self._start_up_questions()
        elm.gate = live.check
        elm.fast = True

    # -- what is asked -----------------------------------------------------------------------------

    def _start_up_questions(self) -> list[Question]:
        e = self.elm
        return [
            Question("rpm", lambda r: r._engine_speed(["rpm"]), pace(0, None, None)),
            Question("volts", lambda r: r._volts(e.battery_voltage()), pace(0, 10.0, 10.0)),
            Question("plan", lambda r: r._plan(), pace(1.0, 1.0, 1.0)),
            Question("status", lambda r: e.monitor_status(), pace(30.0, 30.0, 30.0)),
            Question("stored", lambda r: e.stored_dtcs(), pace(300.0, 300.0, 300.0)),
            Question("pending", lambda r: e.pending_dtcs(), pace(30.0, 30.0, 30.0)),
            Question("permanent", lambda r: e.permanent_dtcs(), pace(300.0, 300.0, 300.0)),
            Question("freeze_frame", lambda r: e.freeze_frame(), pace(300.0, 300.0, 300.0)),
            Question("vin", lambda r: e.vin(), pace(None, None, None), once=True),
            Question("self_tests", lambda r: e.test_results(), pace(None, 600.0, 600.0)),
        ]

    def add(self, key: str, ask: Callable[["Recorder"], object], paces: dict[str, float | None]) -> Question:
        """One more question, from the program that runs the recorder (the hidden items, questions
        from the PC). It is not one of the start-up questions: it waits its pace first."""
        q = Question(key, ask, paces, asked_at=self.clock())
        self.questions.append(q)
        return q

    def _volts(self, volts: float | None) -> None:
        if volts is not None and not self.engine_ran and self.state == WATCH and len(self.watched) < WATCHED_MAX:
            self.watched.append((self.seconds, self.rpm, volts))

    def _plan(self) -> None:
        """Once the car has said which standard readings it has: the questions for them, six to a
        request, and the car's own readings by module. Until it has, this is asked again."""
        supported = self.elm.supported_pids()
        if PIDS["rpm"].pid not in supported:
            raise ElmError("the car has not said which readings it has")
        self._suffix = "1" if self.elm._modules <= 1 else ""  # with two computers, wait for both
        keys = [k for k in sorted(PIDS, key=lambda k: k != "rpm") if PIDS[k].pid in supported]
        fast = [k for k in keys if k not in report.SLOW_PIDS]
        slow = [k for k in keys if k in report.SLOW_PIDS]
        planned: list[Question] = []
        for i in range(0, len(fast), GROUP_MAX):
            group = fast[i : i + GROUP_MAX]
            # While the engine runs these are the pulse, asked one after the other, so the PC gets
            # a row with every one of them, as often as the car answers. Engine off: once a second.
            planned.append(self._group(group, pace(None, 1.0, 0.0)))
        for i in range(0, len(slow), GROUP_MAX):
            planned.append(self._group(slow[i : i + GROUP_MAX], pace(None, 30.0, 10.0)))
        by_visit: dict[tuple, _Module] = {}
        for r in self.car.readings:
            visit = by_visit.setdefault((r.module, r.reply, r.every), _Module(r.module, r.reply, []))
            if (r.service, r.item) not in visit.items:
                visit.items.append((r.service, r.item))
        for (module, _, every), visit in by_visit.items():
            seconds = max(1.0, every * PASS_S)
            planned.append(Question(f"module {module:03X} every {seconds:g} s", lambda r, v=visit: r._visit(v),
                                    pace(None, max(30.0, seconds), seconds)))
        plan = next(q for q in self.questions if q.key == "plan")
        plan.done = True
        at = self.questions.index(plan)
        self.questions[at + 1 : at + 1] = planned
        self._note("recorder", what="planned", standard=keys, questions=[q.key for q in planned])

    def _group(self, keys: list[str], paces: dict) -> Question:
        return Question("+".join(keys), lambda r, keys=tuple(keys): r._engine_speed(list(keys)), paces)

    def _regroup(self, q: Question, missing: list[str]) -> None:
        """Take readings the car doesn't give out of a group, and ask for each on its own now and then."""
        keys = [k for k in q.key.split("+") if k not in missing]
        at = self.questions.index(q)
        q.done = True
        new = [self._group(keys, q.pace)] if keys else []
        new += [self._group([k], pace(None, 300.0, 60.0)) for k in missing]
        for x in new:
            x.asked_at = q.asked_at  # not a start-up question again
        self.questions[at + 1 : at + 1] = new
        self._note("recorder", what="regrouped", left_out=missing, group=keys)

    def _engine_speed(self, keys: list[str]) -> None:
        """Ask for standard readings. One of them being the engine speed, note what it says."""
        missing: list[str] = []
        if "speed" in keys:
            self.speed = None  # until the answer says
        if len(keys) == 1:
            reading = self.elm.read_pid(keys[0])
            got = {} if reading is None else {keys[0]: reading}
        else:
            got = self.elm.read_group(keys, self._suffix)
            missing = [k for k in keys if k not in got]
        if got.get("speed") is not None:
            self.speed = got["speed"].value
        if "rpm" in keys:
            rpm = got.get("rpm")
            self._heard_rpm(None if rpm is None else rpm.value)
        if missing:
            raise LeftOut(missing)

    def _visit(self, visit: _Module) -> None:
        now, e = self.clock(), self.elm
        due = [it for it in visit.items if now >= visit.rest_until.get(it, 0.0)]
        if not due:
            return
        with e.ecu(visit.request, visit.reply):
            if now - self._woke.get(visit.request, -1e9) >= WAKE_EVERY_S:
                try:
                    e.command(self.car.wake + self._suffix)
                except ElmError:
                    pass
                self._woke[visit.request] = now
            for service, item in due:
                try:
                    data = e.read_data(service, item)
                except ElmError:
                    data = None
                # An item the module refuses or doesn't have is asked again only now and then.
                visit.fails[(service, item)] = 0 if data is not None else visit.fails.get((service, item), 0) + 1
                if visit.fails[(service, item)] >= FAILS_IN_A_ROW:
                    visit.fails[(service, item)] = 0
                    visit.rest_until[(service, item)] = now + REST_S[-1]

    # -- what the recorder itself needs to know -------------------------------------------------------

    @property
    def state(self) -> str:
        if self.rpm is not None and self.rpm >= self.engine_on_rpm:
            return RUN
        return WATCH if self.clock() - self._watch_from < self.crank_watch_s else OFF

    def _heard_rpm(self, rpm: float | None) -> None:
        now = self.clock()
        was_running = self.state == RUN
        self.rpm = rpm
        if rpm is None:
            return
        self._heard = now
        if rpm >= self.engine_on_rpm:
            self.engine_ran = True
            if not was_running or self._run_from is None:
                self._run_from = now
            if not was_running:
                self._tell("running")
        else:
            self._run_from = None
            if was_running:
                self._watch_from = now  # it stopped: a start from here on is watched for like the first
                self._tell("engine off")

    def _tell(self, what: str) -> None:
        if self.tell is not None:
            try:
                self.tell(what)
            except Exception as exc:  # noqa: BLE001 - the light is extra
                log.warning("could not show %r: %r", what, exc)

    def _note(self, kind: str, **fields) -> None:
        if self.notes is not None:
            self.notes.event(kind, **fields)

    # -- the loop --------------------------------------------------------------------------------------

    def _next(self, now: float) -> Question | None:
        state = self.state
        wanted = [q for q in self.questions if q.wanted(state, now)]
        pulse = [q for q in wanted if q.pace.get(state) == 0 and q.asked_at is not None]
        self._pulse_owed = [q for q in self._pulse_owed if q in pulse]
        if self._pulse_owed:
            return self._pulse_owed.pop(0) if self._pulse_owed[0].overdue(state, now) >= 0 else None
        others = [q for q in wanted if q not in pulse and q.overdue(state, now) >= 0]
        if others:
            self._pulse_owed = list(pulse)  # after this one, the pulse again
            return max(others, key=lambda q: q.overdue(state, now))  # ties: the first in the list
        due = [q for q in pulse if q.overdue(state, now) >= 0]
        return min(due, key=lambda q: q.asked_at) if due else None

    def step(self) -> bool:
        """Ask the next question that is due. False when none is."""
        if self.elm.lost_settings:
            # The adapter said it restarted on its own (a voltage dip): it is on its default
            # settings whatever it answers now, so it is set up again first.
            self._note("recorder", what="adapter reset itself")
            try:
                self.recover(self.elm)
                self._woke.clear()
            except ElmError as exc:
                log.info("adapter not set up again yet: %s", exc)
        now = self.clock()
        q = self._next(now)
        if q is None:
            return False
        self.asked += 1
        try:
            q.ask(self)
        except LeftOut as exc:
            self._left_out(q, exc.keys)
        except ElmError as exc:
            if not q.fails:
                q.failing_since = now
            q.fails += 1
            if "rpm" in q.key.split("+"):
                self.rpm = None  # no word on the engine: the next answer says
            if q.fails >= FAILS_IN_A_ROW and self._heard > q.failing_since:
                # It keeps failing while the car answers others: let it rest.
                q.fails = 0
                q.rest_until = self.clock() + REST_S[min(q.rests, len(REST_S) - 1)]
                q.rests += 1
                self._note("recorder", what="resting", question=q.key, why=str(exc)[:200],
                           seconds=q.rest_until - self.clock())
        except live.Refused as exc:
            q.done = True  # a question that isn't read-only is never asked again
            log.error("question %s refused by the gate: %s", q.key, exc)
            self._note("recorder", what="refused", question=q.key, why=str(exc)[:200])
        else:
            q.fails = q.rests = 0
            q.gap = ()
            self._adapter_lost = None
        finally:
            q.asked_at = self.clock()
        if not self.ready and all(x.asked_at is not None for x in self.questions):
            self.ready = True
            self._note("recorder", what="ready", seconds=round(self.clock() - self._began, 3))
            self._tell("ready")
        return True

    def _left_out(self, q: Question, missing: list[str]) -> None:
        """The car lists a reading and its answer doesn't have it. Bytes lost on the way can look
        like that too, so the request is asked once more at once, and only the same gap twice counts.

        With the engine off that is how some cars answer (readings that exist only while it runs):
        the gap is remembered, and the same gap is then taken as it comes. Once the engine has
        run for ``SETTLE_S`` it is a reading the car doesn't give: it is taken out of its group,
        so the others come whole, and asked for on its own now and then."""
        settled = self._run_from is not None and self.clock() - self._run_from >= SETTLE_S
        if q.gap == tuple(missing) and not settled:
            return
        try:
            q.ask(self)
        except LeftOut as again:
            if again.keys != missing:
                return
            if settled:
                self._regroup(q, missing)
            elif q.gap != tuple(missing):
                q.gap = tuple(missing)
                self._note("recorder", what="left out with the engine off", question=q.key, left_out=missing)
        except ElmError:
            pass
        else:
            q.gap = ()

    @property
    def heard_at(self) -> float:
        """When the car last answered with its engine speed, on ``clock``."""
        return self._heard

    @property
    def seconds(self) -> float:
        """How long it has been recording."""
        return self.clock() - self._began

    def run(self, stop: threading.Event) -> str:
        """Ask until ``stop`` is set (anything with ``is_set()`` and ``wait(seconds)``), the car goes quiet
        for ``key_off_s``, the adapter is gone for ``adapter_gone_s``, or the journal it was writing
        stops. Returns why it ended."""
        self._note("recorder", what="begun", version=VERSION, car=self.car.key)
        reason = STOPPED
        kept = self.notes is not None and getattr(self.notes, "recording", False)
        while not stop.is_set():
            if kept and not self.notes.recording:
                reason = JOURNAL_STOPPED
                break
            try:
                busy = self.step()
            except (TransportError, OSError) as exc:
                now = self.clock()
                if self._adapter_lost is None:
                    self._adapter_lost = now
                    self._note("recorder", what="adapter lost", why=str(exc)[:200])
                if now - self._adapter_lost >= self.adapter_gone_s:
                    reason = ADAPTER_GONE
                    break
                try:
                    self.recover(self.elm)
                    self._woke.clear()
                except (ElmError, TransportError, OSError) as again:
                    log.info("adapter not back yet: %s", again)
                stop.wait(0.2)
                continue
            if self.clock() - self._heard >= self.key_off_s and self._adapter_lost is None:
                reason = CAR_QUIET
                break
            if not busy:
                stop.wait(MIN_GAP_S / 2)
        self._note("recorder", what="ended", reason=reason, asked=self.asked, engine_ran=self.engine_ran)
        self.elm.fast = False
        return reason


def what_a_journal_holds(path) -> dict:
    """The little the Pi needs to know of a journal the power cut off: how long it ran and whether
    the engine did. (The PC works out everything else.)"""
    from . import journal

    first = last = None
    ran, lines = False, 0
    for line in journal.read(path):
        t = line.get("t")
        if t is None:
            continue
        if "journal" in line:
            first = last = t  # the lines after the header that are older than it were asked before the recording
            continue
        lines += 1
        first, last = (t if first is None else first), max(t, last or t)
        rx = str(line.get("rx") or "")
        at = rx.find("410C")
        if at >= 0 and not ran:
            try:
                ran = int(rx[at + 4 : at + 8], 16) / 4 >= 400
            except ValueError:
                pass
    return {"lines": lines, "seconds": 0.0 if first is None else last - first, "engine_ran": ran}
