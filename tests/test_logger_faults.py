"""Faults the in-Jeep logger must record through (found in the 12/23/2026 debug, one test or more each).

The truck, the adapter or the Pi's clock misbehaves in the middle of a recording; the drive must
still end up as one record that says what happened."""

import json
import os
import select
import threading
import time

import pytest

from wrangler_obd import battery, carlogger, monitor as monitor_mod, report, sync
from wrangler_obd.elm327 import Elm327
from wrangler_obd.simulator import SimulatedTransport
from wrangler_obd.transport import SerialTransport, TransportError

from test_carlogger import StoppableVehicle, logger_for
from test_checks import CrankFaultTransport, KeyOnVehicle, _crank_doc, _key_on_logger


def _off_once_seen_running(lg, vehicle, after_s: float) -> None:
    """Switch the engine off a while after the logger's samples first show it running. It goes by the
    logger's progress, not by the clock: on a slow machine the read of the codes can outlast any fixed
    time, and an engine switched off before the first sample is another case than these tests are about."""
    def run():
        while not (lg.monitor and lg.monitor.engine_on_at is not None):
            time.sleep(0.05)
        time.sleep(after_s)
        vehicle.engine_off = True
    threading.Thread(target=run, daemon=True).start()


def _drives(lg):
    return lg.store.finished()


def _run(lg, seconds, *events):
    """The whole drive loop for ``seconds``, with (when, what) events."""
    timers = [threading.Timer(at, what) for at, what in [*events, (seconds, lg.quit.set)]]
    for t in timers:
        t.start()
    lg._drive_loop()


class SlowTransport(SimulatedTransport):
    delay = 0.01

    def read_until_prompt(self, timeout):
        time.sleep(self.delay)
        return super().read_until_prompt(timeout)


# -- 1: a USB adapter that drops off ---------------------------------------------------


class PtyAdapter:
    """The simulator behind a pseudo-terminal, so the real pyserial is in between. ``pull`` unplugs it."""

    def __init__(self, vehicle):
        self.sim = SimulatedTransport(vehicle)
        self.fds = None
        self.plug()

    def plug(self):
        import pty
        import tty

        master, slave = pty.openpty()
        tty.setraw(master)
        tty.setraw(slave)
        self.fds, self.path = (master, slave), os.ttyname(slave)
        threading.Thread(target=self._serve, args=(self.fds,), daemon=True).start()

    def pull(self, back_after=None):
        fds, self.fds, self.path = self.fds, None, None
        for fd in reversed(fds):
            os.close(fd)
        if back_after is not None:
            threading.Timer(back_after, self.plug).start()

    def _serve(self, fds):
        buf = b""
        while self.fds is fds:
            try:
                if not select.select([fds[0]], [], [], 0.02)[0]:
                    continue  # never blocked in a read, so closing really unplugs it
                buf += os.read(fds[0], 1024)
                while b"\r" in buf:
                    cmd, buf = buf.split(b"\r", 1)
                    cmd = cmd.replace(b"\x7f", b"")
                    if self.fds is not fds:
                        return
                    if cmd:
                        self.sim.write(cmd + b"\r")
                    os.write(fds[0], self.sim._pending if cmd else b">")
            except (OSError, ValueError):
                return

    def open(self):
        if self.path is None:
            raise TransportError("the OBDLink is not plugged in")
        return Elm327(SerialTransport(self.path))


@pytest.fixture
def pty_only():
    pytest.importorskip("pty")
    pytest.importorskip("serial")


def test_an_unplugged_usb_adapter_is_a_transport_error(pty_only):
    adapter = PtyAdapter(StoppableVehicle())
    elm = adapter.open()
    elm.connect()
    adapter.pull()
    time.sleep(0.1)
    for call in (lambda: elm.transport.write(b"010C\r"), lambda: elm.transport.read_until_prompt(1),
                 lambda: elm.transport.read_for(0.5)):
        with pytest.raises(TransportError):
            call()
    elm.close()


def test_usb_errors_of_every_kind_are_transport_errors():
    import serial

    from wrangler_obd import transport

    class Port:
        in_waiting = 0

        def __init__(self, exc):
            self.exc = exc

        def fail(self, *a):
            raise self.exc

        reset_input_buffer = write = flush = read = close = fail

    for exc in (serial.SerialException("gone"), OSError(5, "Input/output error"), transport._TermiosError(5, "gone"),
                TypeError("an integer is required")):
        t = SerialTransport.__new__(SerialTransport)
        t._ser = Port(exc)
        with pytest.raises(TransportError):
            t.write(b"x")
        with pytest.raises(TransportError):
            t.read_until_prompt(1)
    t._ser = Port(OSError(5, "gone"))
    t.close()  # nothing left to close


def test_usb_pulled_during_the_crank_with_the_real_serial_library(tmp_path, pty_only):
    vehicle = KeyOnVehicle(start_at=4)
    adapter = PtyAdapter(vehicle)
    lg, _ = logger_for(tmp_path)
    lg.open_elm = adapter.open
    elm = lg._connect()
    threading.Timer(4.3 - vehicle.elapsed(), lambda: adapter.pull(back_after=1.0)).start()
    _off_once_seen_running(lg, vehicle, 3)
    doc, meta = _crank_doc(lg.record(elm, key_on=True))
    assert meta["engine_started"] and meta["end_reason"] == "engine off"
    assert doc["cranking"]["cranking_min_v"] < 10.8 and doc["cranking"]["lost_contact_s"] >= 0.9
    assert doc["crank_contact_gaps"][0]["to_s"] is not None


# -- 2: the engine already running, and a slow read of the codes ---------------------------


def test_a_slow_first_read_with_the_engine_running_does_not_lose_the_drive(tmp_path):
    lg, vehicle = logger_for(tmp_path, engine_off_s=1.5)
    transport = SlowTransport(vehicle)
    transport.delay = 0.03  # over 100 requests before the first sample: far longer than engine_off_s
    lg.open_elm = lambda: Elm327(transport)
    elm = lg._connect()
    first = []

    def later():
        while not (lg.monitor and lg.monitor.count):
            time.sleep(0.05)
        first.append(lg.monitor.window()[0][0])
        time.sleep(2)
        vehicle.engine_off = True
    threading.Thread(target=later, daemon=True).start()
    folder = lg.record(elm)
    assert first[0] > 1.5  # the read did take longer than the engine-off time
    _, meta = _crank_doc(folder)
    assert meta["end_reason"] == "engine off" and meta["duration_s"] >= 2


# -- 3: the Pi's clock is corrected during a recording ----------------------------------------


@pytest.fixture
def clock(monkeypatch):
    """The wall clock, which can be stepped. The monotonic clock is left alone, as on a real Pi."""
    real, step = time.time, [0.0]
    monkeypatch.setattr(time, "time", lambda: real() + step[0])
    return step


@pytest.mark.parametrize("step", [3 * 86400, -3600])
def test_a_clock_correction_does_not_split_or_freeze_a_drive(tmp_path, clock, step):
    lg, vehicle = logger_for(tmp_path, engine_off_s=1.5)
    seen = []

    def correct():
        seen.append(lg.monitor.count)
        clock[0] = step

    _run(lg, 8, (3, correct), (5.5, lambda: seen.append(lg.monitor.count if lg.monitor else 0)))
    (folder,) = _drives(lg)
    _, meta = _crank_doc(folder)
    assert meta["end_reason"] == "logger stopped" and 4 < meta["duration_s"] < 9
    assert seen[1] > seen[0] + 10  # kept logging right after the step
    # Dated by the corrected clock, and it says that it was corrected.
    assert abs(meta["end_epoch"] - time.time()) < 10 and 4 < meta["end_epoch"] - meta["start_epoch"] < 12
    assert abs(meta["clock_corrected_s"] - step) < 2


def test_a_clock_correction_at_key_on_is_not_a_no_start(tmp_path, clock):
    vehicle = KeyOnVehicle(start_at=4)
    lg = _key_on_logger(tmp_path, vehicle, no_start_min_s=1)
    _run(lg, 9, (2, lambda: clock.__setitem__(0, 3 * 86400.0)))
    (folder,) = _drives(lg)
    doc, meta = _crank_doc(folder)
    assert meta["engine_started"] and "kind" not in meta and meta["duration_s"] < 10
    assert doc["cranking"]["crank_s"] < 3


def test_a_drive_cut_off_after_a_clock_correction_is_dated_by_the_corrected_clock(tmp_path):
    log = tmp_path / "log.csv"
    log.write_text("timestamp,elapsed_s,rpm (rpm)\n2026-12-20T08:00:00.000+00:00,1.0,700\n"
                   "2026-12-23T08:00:09.000+00:00,10.0,700\n2026-12-23T08:0")
    assert carlogger._start_epoch(log) == 1798012800.0  # 2026-12-23 08:00:00


# -- 4: cranked before the ready light -----------------------------------------------------------


@pytest.mark.parametrize("kind", ["can", "usb"])
def test_cranking_while_the_codes_are_read_is_one_drive_with_its_crank(tmp_path, kind):
    vehicle = KeyOnVehicle(start_at=1.5)
    lg = _key_on_logger(tmp_path, vehicle, no_start_min_s=1)
    transport = CrankFaultTransport(vehicle, kind, 2.0)
    slow = transport.read_until_prompt
    transport.read_until_prompt = lambda timeout: (time.sleep(0.03), slow(timeout))[1]
    elm = lg._connect()
    elm.transport = transport
    phases = []
    threading.Timer(1.6 - vehicle.elapsed(), lambda: phases.append(lg.monitor.phase)).start()
    _off_once_seen_running(lg, vehicle, 2.5)
    doc, meta = _crank_doc(lg.record(elm, key_on=True))
    assert phases == ["reading"]
    assert meta["engine_started"] and "kind" not in meta and meta["end_reason"] == "engine off"
    assert "key_on_no_start" not in doc and len(_drives(lg)) == 1
    # What the crank interrupted was read again: nothing is missing from the start of the drive.
    assert doc["trouble_codes"]["stored"][0]["code"] == "P0456" and doc["onboard_tests"]
    assert any(m["key"].startswith("trans") for m in doc["manufacturer_readings"])
    assert doc["cranking"]["before_ready"] and doc["crank_contact_gaps"][0]["to_s"] is not None
    if kind == "can":  # without USB there is no voltage reading either
        crank = doc["cranking"]
        assert crank["cranking_min_v"] < 10.8
        # Too few voltage readings during the crank (a machine that stalled) and the logger does not give
        # its length: it gives the longest it can have been.
        assert crank["crank_s"] < 3 if crank["crank_s"] is not None else crank["crank_s_at_most"] > 0


def test_an_engine_that_starts_and_stalls_while_the_codes_are_read_is_not_filed_as_no_start(tmp_path):
    vehicle = KeyOnVehicle(start_at=1.5)
    lg = _key_on_logger(tmp_path, vehicle, no_start_min_s=1, crank_wait_s=25)
    transport = CrankFaultTransport(vehicle, "can", 2.0)
    slow = transport.read_until_prompt
    transport.read_until_prompt = lambda timeout: (time.sleep(0.03), slow(timeout))[1]
    elm = lg._connect()
    elm.transport = transport
    stalled_in = []

    def stall():  # as soon as the logger has seen it run: long before the read of the codes is over
        while not (lg.monitor and lg.monitor.engine_ran):
            time.sleep(0.02)
        stalled_in.append(lg.monitor.phase)
        vehicle.engine_off = True
    threading.Thread(target=stall, daemon=True).start()
    doc, meta = _crank_doc(lg.record(elm, key_on=True))
    assert stalled_in == ["reading"]
    assert meta["engine_started"] and "kind" not in meta and meta["end_reason"] == "engine off"
    assert "key_on_no_start" not in doc and doc["cranking"]["before_ready"]


def test_no_start_is_not_filed_when_the_engine_turns_out_to_be_running(tmp_path):
    vehicle = KeyOnVehicle(start_at=3)
    lg = _key_on_logger(tmp_path, vehicle, crank_ride_through_s=1, no_start_min_s=1, key_off_probe_s=1)
    elm = lg._connect()
    elm.transport = CrankFaultTransport(vehicle, "can", 1.6)  # silent longer than it is waited for
    folder = lg.record(elm, key_on=True)
    doc, meta = _crank_doc(folder)
    assert meta["engine_started"] and "kind" not in meta and "key_on_no_start" not in doc
    assert "Key on, no start" not in (folder / "report.md").read_text(encoding="utf-8")
    assert doc["cranking"]["cranking_min_v"] < 10.8


def test_an_item_that_always_fails_does_not_end_the_recording(tmp_path):
    vehicle = KeyOnVehicle(start_at=5)
    lg = _key_on_logger(tmp_path, vehicle)
    elm = lg._connect()
    real = elm.transport._handle
    elm.transport._handle = lambda cmd: "BUFFER FULL" if cmd.startswith("06") else real(cmd)
    _off_once_seen_running(lg, vehicle, 3)
    doc, meta = _crank_doc(lg.record(elm, key_on=True))
    assert meta["engine_started"] and meta["end_reason"] == "engine off"
    assert not doc["onboard_tests"] and doc["trouble_codes"]["stored"]


# -- 5: one bad answer during a drive ---------------------------------------------------------------


class GlitchTransport(SimulatedTransport):
    """``bad`` holds what the next requests to the truck get: an error text, or None for no answer."""

    def __init__(self, vehicle):
        super().__init__(vehicle)
        self.bad: list = []
        self.silent = False

    def _handle(self, cmd):
        if self.bad and not cmd.startswith("AT"):
            text = self.bad.pop(0)
            self.silent = text is None
            return text or ""
        return super()._handle(cmd)

    def read_until_prompt(self, timeout):
        if self.silent:
            self.silent = False
            time.sleep(0.5)
            raise TransportError("timed out waiting for adapter prompt (got b'')")
        return super().read_until_prompt(timeout)


@pytest.mark.parametrize("bad", ["CAN ERROR", None])
def test_one_bad_answer_does_not_split_a_drive(tmp_path, bad):
    lg, vehicle = logger_for(tmp_path)
    transport = GlitchTransport(vehicle)
    lg.open_elm = lambda: Elm327(transport)
    # Two in a row: after one, a grouped request is followed by a single one, and nothing is missed.
    _run(lg, 7, (3, lambda: transport.bad.extend([bad] * (2 if bad else 1))))
    (folder,) = _drives(lg)
    doc, meta = _crank_doc(folder)
    assert meta["end_reason"] == "logger stopped" and meta["duration_s"] > 4 and meta["error"] is None
    (gap,) = doc["contact_gaps"]
    assert gap["to_s"] - gap["from_s"] < 3
    assert "## Gaps in contact" in (folder / "report.md").read_text(encoding="utf-8")


def test_a_real_loss_of_contact_still_ends_the_drive(tmp_path):
    lg, vehicle = logger_for(tmp_path, drive_ride_through_s=1, key_off_probe_s=0.5)
    transport = GlitchTransport(vehicle)
    lg.open_elm = lambda: Elm327(transport)
    elm = lg._connect()
    threading.Timer(2.5, lambda: transport.bad.extend(["CAN ERROR"] * 9999)).start()
    doc, meta = _crank_doc(lg.record(elm))
    assert "CANERROR" in meta["error"] and doc["contact_lost_at_s"] > 0 and "contact_gaps" not in doc


def test_hidden_items_that_keep_silencing_the_adapter_are_given_up(tmp_path):
    lg, vehicle = logger_for(tmp_path)

    class Items:
        reads = 0

        def start(self, folder): pass
        def flush(self, to_disk=False): pass
        def finish(self): return {"reads": Items.reads}

        def read_some(self, elm, t):
            Items.reads += 1
            raise TransportError("timed out")

    elm = lg._connect()
    m = monitor_mod.Monitor(elm, tmp_path / "d", items=Items(), drive_ride_through_s=5)
    m.start()
    time.sleep(3)
    m.stop()
    m.join(20)
    assert m.error is None and Items.reads == monitor_mod.ITEM_DROPS_MAX
    assert "timed out" in m.item_summary["error"] and m.count > 10


# -- 6: a weak battery ------------------------------------------------------------------------------------


def _weak(recovers_to, second_at, first_rpm=150.0):
    """At rest 12.3 V, a failed 3 s crank at 5 s, then ``recovers_to``, a 2 s crank that starts it."""
    watch, t = battery.CrankWatch(), 0.0
    while watch.watching and t < 60:
        rpm, volts = 0.0, 12.3
        if 5 <= t < 8:
            rpm, volts = first_rpm, 8.8
        elif t >= 8:
            volts = recovers_to
        if second_at <= t < second_at + 2:
            rpm, volts = 160.0, 8.2
        elif t >= second_at + 2:
            rpm, volts = 700.0, 12.4
        watch.feed(t, rpm, volts)
        t = round(t + 0.1, 1)
    return watch.result


@pytest.mark.parametrize("second_at", [15, 28, 50])
@pytest.mark.parametrize("recovers_to", [11.8, 11.0, 12.2])
def test_each_crank_of_a_weak_battery_is_its_own(second_at, recovers_to):
    got = _weak(recovers_to, second_at)
    first, second = got["attempts"]
    assert (first["at_s"], first["crank_s"], first["cranking_min_v"], first["started"]) == (5.0, 3.0, 8.8, False)
    assert second["at_s"] == second_at and second["crank_s"] == 2.0 and second["started"]
    assert second["resting_v"] == recovers_to
    assert got["resting_v"] == 12.3 and got["crank_s"] == 2.0 and got["cranking_min_v"] == 8.2


def test_a_failed_crank_the_truck_went_silent_in_is_still_an_attempt():
    first, second = _weak(11.8, 15, first_rpm=None)["attempts"]
    assert first["crank_s"] == 3.0 and not first["started"] and second["started"]


def test_a_failed_crank_with_no_voltage_reading_does_not_run_into_the_next():
    w = battery.CrankWatch()
    for i in range(50):
        w.feed(i / 10, 0.0, 12.3)
    w.lost(5.0, 3.0)  # USB gone for the whole attempt
    for i in range(80, 150):
        w.feed(i / 10, 0.0, 11.8)
    for i in range(150, 170):
        w.feed(i / 10, 160.0, 8.2)
    w.feed(17.0, 700.0, 12.4)
    assert w.result["crank_s"] == 2.0 and w.attempts[-1]["resting_v"] == 11.8 and len(w.attempts) == 1


def test_a_slow_crank_below_100_rpm_is_followed_to_its_end():
    first, _ = _weak(11.8, 15, first_rpm=60.0)["attempts"]
    assert first["crank_s"] == 3.0


def test_a_long_crank_is_not_cut_at_20_seconds():
    w = battery.CrankWatch()
    for i in range(300):
        w.feed(i / 10, 0.0 if i < 20 else 140.0, 12.4 if i < 20 else 9.5)
    w.feed(30.0, 800.0, 14.0)
    assert w.result["crank_s"] == 28.0 and "attempts" not in w.result


def test_a_gap_or_a_load_with_the_key_on_is_not_a_crank():
    w = battery.CrankWatch()
    for i in range(20):
        w.feed(i / 10, 0.0, 12.4)
    w.lost(2.0, 0.5)  # one missed answer, no dip
    for i in range(25, 300):
        w.feed(i / 10, 0.0, 11.5)  # headlights left on
    assert w.watching and w.attempts == [] and w.crank_start is None
    w.feed(30.0, 180.0, 9.9)
    w.feed(31.0, 700.0, 14.0)
    assert w.result["cranking_min_v"] == 9.9 and w.result["resting_v"] == 11.5 and w.result["crank_s"] == 1.0


def test_every_attempt_is_in_the_report():
    crank = _weak(11.8, 15)
    text = "\n".join(report._drive_markdown({}, crank))
    assert "Every attempt to start" in text and "| 5.0 | 12.3 | 8.8 | 3.0 | no |" in text


# -- 7: a long Mode 06 read during the drive ---------------------------------------------------------------


def test_a_long_self_test_read_does_not_end_the_drive(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor_mod, "SELF_TEST_S", 1.5)
    real = report.self_test_reading

    def slow(elm, t):
        time.sleep(5)
        return real(elm, t)
    monkeypatch.setattr(report, "self_test_reading", slow)
    lg, vehicle = logger_for(tmp_path, engine_off_s=1.5)
    _run(lg, 16)
    (folder,) = _drives(lg)
    doc, meta = _crank_doc(folder)
    assert meta["end_reason"] == "logger stopped" and meta["duration_s"] > 6 and doc["self_tests"]


def test_the_engine_off_timer_counts_only_samples():
    m = monitor_mod.Monitor(None, "x", engine_on_rpm=300)
    m._note_engine(10.0, 700)
    assert m.engine_off_for_s == 0
    m._note_engine(45.0, 0)     # a 35 s pause, then the engine is seen off
    assert m.engine_off_for_s == 0
    m._note_engine(60.0, None)
    assert m.engine_off_for_s == 15
    m._note_engine(61.0, 650)
    assert m.engine_off_for_s == 0 and m.engine_on_at == 61.0


def test_no_start_kind_is_unchanged_for_a_real_no_start(tmp_path):
    lg = _key_on_logger(tmp_path, KeyOnVehicle(start_at=999), crank_wait_s=2, no_start_min_s=1)
    _, meta = _crank_doc(lg.record(lg._connect(), key_on=True))
    assert meta["kind"] == sync.NO_START and not meta["engine_started"]
