"""The journal: every exchange with the adapter kept as it was, and never at the drive's cost."""

import gzip
import json
import threading

import pytest

from test_carlogger import TOKEN, logger_for, pc  # noqa: F401 - pc is a fixture
from wrangler_obd import carlogger, journal, receiver
from wrangler_obd.elm327 import Elm327
from wrangler_obd.simulator import SimulatedTransport
from wrangler_obd.transport import TransportError


class Clock:
    """A clock the test moves by hand, so nothing here waits for real time."""

    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


def lines(path):
    return list(journal.read(path))


# -- the journal on its own -------------------------------------------------------------


def test_an_exchange_is_one_line_with_the_bytes_as_they_were(tmp_path):
    clock = Clock()
    j = journal.Journal(clock=clock, wall=lambda: 1_800_000_000.0)
    assert j.open(tmp_path / journal.FILE, drive_id="d1")
    j.sent(b"010C1\r")
    clock.t += 0.041
    j.received(b"41 0C 0B B8 \r\r>")
    j.sent(b"ATRV\r")
    clock.t += 0.5
    j.received(None, error=TransportError("no answer"))
    j.event("power", outside=False)
    assert j.close() == {"lines": 5, "bytes": j.bytes, "error": None}
    header, ask, failed, power, end = lines(tmp_path / journal.FILE)
    assert header == {"journal": 1, "source": "vehicle", "t": 100.0, "wall": 1_800_000_000.0, "drive_id": "d1"}
    assert ask == {"t": 100.0, "tx": "010C1\r", "ms": 41, "rx": "41 0C 0B B8 \r\r>"}
    assert failed == {"t": 100.041, "tx": "ATRV\r", "ms": 500, "err": "TransportError: no answer"}
    assert power == {"t": 100.541, "ev": "power", "outside": False}
    assert end["ev"] == "clock"


def test_every_byte_value_comes_back_unchanged(tmp_path):
    j = journal.Journal()
    j.open(tmp_path / journal.FILE)
    everything = bytes(range(256))
    j.sent(b"0100\r")
    j.received(everything)
    j.close()
    assert lines(tmp_path / journal.FILE)[1]["rx"].encode("latin-1") == everything


def test_a_request_that_could_not_be_sent_and_two_requests_in_a_row(tmp_path):
    j = journal.Journal(clock=Clock())
    j.open(tmp_path / journal.FILE)
    j.sent(b"010C\r", error=TransportError("unplugged"))
    j.sent(b"ATMA\r")
    j.sent(b"\r")          # the first never got its own reply
    j.received(b"STOPPED\r>")
    j.received(b">")       # and something came without being asked again
    j.close()
    got = lines(tmp_path / journal.FILE)[1:-1]
    assert got[0] == {"t": 100.0, "tx": "010C\r", "err": "TransportError: unplugged", "at": "write"}
    assert got[1] == {"t": 100.0, "tx": "ATMA\r"}
    assert got[2] == {"t": 100.0, "tx": "\r", "ms": 0, "rx": "STOPPED\r>"}
    assert got[3] == {"t": 100.0, "rx": ">"}


def test_what_was_said_before_the_drive_is_written_first(tmp_path):
    j = journal.Journal(clock=Clock())
    j.sent(b"ATZ\r")
    j.received(b"ELM327 v1.4b\r>")
    j.event("adapter", what="opened")
    assert not j.recording
    j.open(tmp_path / journal.FILE)
    j.sent(b"010C\r")
    j.received(b"41 0C 00 00\r>")
    j.close()
    got = lines(tmp_path / journal.FILE)
    assert [d.get("tx") or d.get("ev") or "header" for d in got] == ["header", "ATZ\r", "adapter", "010C\r", "clock"]
    # ...and only once: the next drive does not get them again.
    j.open(tmp_path / "second.jsonl")
    j.close()
    assert [d.get("ev", "header") for d in lines(tmp_path / "second.jsonl")] == ["header", "clock"]


def test_the_wall_clock_is_noted_now_and_then(tmp_path):
    clock, wall = Clock(), Clock(1_800_000_000.0)
    j = journal.Journal(clock=clock, wall=wall)
    j.open(tmp_path / journal.FILE)
    for _ in range(4):
        clock.t += 20
        wall.t += 20
        j.event("tick")
    wall.t += 3600 + 20  # the Pi joined the home WiFi and its clock was corrected
    clock.t += 20
    j.event("tick")
    j.close()
    clocks = [d for d in lines(tmp_path / journal.FILE) if d.get("ev") == "clock"]
    assert [round(d["t"]) for d in clocks] == [140, 180, 200]
    assert clocks[-1]["wall"] - clocks[-2]["wall"] == 3620 and clocks[-1]["t"] - clocks[-2]["t"] == 20


def test_a_last_line_cut_short_by_a_power_loss_is_left_out(tmp_path):
    path = tmp_path / journal.FILE
    j = journal.Journal()
    j.open(path)
    j.sent(b"010C\r")
    j.received(b"41 0C 0B B8\r>")
    j.close()
    whole = len(lines(path))
    with open(path, "a", encoding="utf-8") as fh:
        fh.write('{"t":5.0,"tx":"010D\\r","rx":"41 0')
    assert len(lines(path)) == whole


def test_packing_keeps_every_line_and_a_cut_packed_file_gives_what_it_has(tmp_path):
    j = journal.Journal()
    j.open(tmp_path / journal.FILE)
    for n in range(500):
        j.sent(b"010C1\r")
        j.received(f"41 0C {n % 256:02X} 00 \r\r>".encode())
    j.close()
    before = lines(tmp_path / journal.FILE)
    packed = journal.pack(tmp_path)
    assert packed == tmp_path / journal.PACKED and not (tmp_path / journal.FILE).exists()
    assert lines(packed) == before and journal.find(tmp_path) == packed
    assert packed.stat().st_size < j.bytes / 5
    assert journal.pack(tmp_path) == packed  # again: nothing to do
    packed.write_bytes(packed.read_bytes()[: packed.stat().st_size // 2])
    assert 0 < len(lines(packed)) < len(before)
    assert journal.pack(tmp_path / "nothing-here") is None and journal.find(tmp_path / "nothing-here") is None


def test_packing_that_fails_leaves_the_plain_file(tmp_path, monkeypatch):
    j = journal.Journal()
    j.open(tmp_path / journal.FILE)
    j.close()

    def broken(*a, **k):
        raise OSError("card error")

    monkeypatch.setattr(journal.gzip, "GzipFile", broken)
    assert journal.pack(tmp_path) == tmp_path / journal.FILE
    assert sorted(p.name for p in tmp_path.iterdir()) == [journal.FILE]


def test_it_stops_at_its_size_limit_and_on_a_nearly_full_card(tmp_path):
    clock = Clock()
    j = journal.Journal(clock=clock, max_bytes=2000)
    j.open(tmp_path / "a.jsonl")
    for _ in range(100):
        clock.t += 1
        j.sent(b"010C1\r")
        j.received(b"41 0C 0B B8 \r\r>")
    assert not j.recording and "size limit" in j.error
    assert lines(tmp_path / "a.jsonl")[-1]["ev"] == "journal" and j.bytes < 3000

    free = [900.0]
    j = journal.Journal(clock=clock, min_free_mb=500, free_mb=lambda path: free[0])
    assert j.open(tmp_path / "b.jsonl")
    free[0] = 400.0
    for _ in range(10):
        clock.t += 1
        j.event("tick")
    assert not j.recording and "nearly full" in j.error
    assert not j.open(tmp_path / "c.jsonl") and not (tmp_path / "c.jsonl").exists()
    assert "nearly full" in j.close()["error"]


def test_no_call_raises_whatever_goes_wrong(tmp_path):
    j = journal.Journal()
    assert not j.open(tmp_path / "no-such-folder" / journal.FILE)
    assert j.error and not j.recording
    j.sent(b"010C\r")
    j.received(b"41 0C 00 00\r>")
    j.open(tmp_path / journal.FILE)

    class Broken:
        def write(self, text):
            raise OSError("no space left on device")

        def flush(self):
            raise OSError("no space left on device")

        def fileno(self):
            raise OSError("closed")

        def close(self):
            raise OSError("closed")

    j._fh = Broken()
    j.sent(b"010C\r")
    j.received(b"41 0C 00 00\r>")
    j.event("power", outside=True)
    assert "no space left" in j.error and not j.recording
    assert "no space left" in j.close()["error"]
    j.sent("not bytes")  # even nonsense
    j.event("x", thing=object())


# -- the adapter driver -----------------------------------------------------------------


def test_the_driver_notes_what_it_sends_and_gets_and_works_the_same_without(tmp_path):
    plain = Elm327(SimulatedTransport())
    plain.connect()
    noted = Elm327(SimulatedTransport())
    noted.journal = journal.Journal()
    noted.journal.open(tmp_path / journal.FILE)
    noted.connect()
    assert plain.read_pid("coolant_temp").value == noted.read_pid("coolant_temp").value
    noted.journal.close()
    got = [d for d in lines(tmp_path / journal.FILE) if "tx" in d]
    assert got[0]["tx"] == "ATZ\r" and "ELM327" in got[0]["rx"] and got[0]["rx"].endswith(">")
    assert got[-1]["tx"] == "0105\r" and got[-1]["rx"].replace(" ", "").startswith("4105")


def test_the_driver_notes_a_failed_read_and_still_raises_it(tmp_path):
    elm = Elm327(SimulatedTransport())
    elm.connect()
    elm.journal = journal.Journal()
    elm.journal.open(tmp_path / journal.FILE)

    def gone(timeout):
        raise TransportError("adapter did not answer")

    elm.transport.read_until_prompt = gone
    with pytest.raises(TransportError):
        elm.command("010C")
    elm.journal.close()
    assert lines(tmp_path / journal.FILE)[1]["err"] == "TransportError: adapter did not answer"


# -- the logger -------------------------------------------------------------------------


def test_a_drive_carries_its_journal_to_the_pc(tmp_path, pc):  # noqa: F811
    data, port = pc
    lg, vehicle = logger_for(tmp_path, port)
    elm = lg._connect()
    lg.check_power(0.0, True)
    threading.Timer(4, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm)
    names = {p.name for p in folder.iterdir()}
    assert journal.PACKED in names and journal.FILE not in names and not any(n.endswith(".tmp") for n in names)
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["journal"]["error"] is None and meta["journal"]["file"] == journal.PACKED
    got = lines(folder / journal.PACKED)
    assert len(got) == meta["journal"]["lines"]
    header = got[0]
    assert header["journal"] == 1 and header["source"] == "simulator" and header["vehicle"] == "jeep"
    assert header["drive_id"] == meta["drive_id"] and header["kind"] == "drive"
    asked = [d["tx"] for d in got if "tx" in d]
    assert asked[0] == "ATZ\r"            # the adapter being set up, from before the drive began
    assert asked.count("03\r") >= 1      # the codes
    assert sum(a.startswith("010C") for a in asked) > 5
    events = [d for d in got if "ev" in d]
    assert events[0] == {"t": events[0]["t"], "ev": "adapter", "what": "opened", "transport": "SimulatedTransport"}
    assert any(d["ev"] == "power" and d["outside"] is True for d in events)
    began, saving, ended = [d for d in events if d["ev"] == "logger"]
    assert began["what"] == "recording" and ended["what"] == "ended" and ended["reason"] == "engine off"
    # The read at the end of the recording (codes, self-tests) comes after "saving".
    assert saving["what"] == "saving" and [d["tx"] for d in got if "tx" in d and d["t"] >= saving["t"]].count("03\r") == 1
    # The recording's own clock can be lined up with the journal's: the first row of log.csv is a
    # request for the engine speed at that moment.
    zero = began["t"] - began["elapsed"]
    first = float((folder / "log.csv").read_text().splitlines()[1].split(",")[1])
    assert any(d.get("tx", "").startswith("010C") and abs(d["t"] - zero - first) < 0.005 for d in got)
    times = [d["t"] for d in got[1:]]
    assert times == sorted(times)
    # The same rows are in log.csv: the journal is beside it, not in its place.
    assert (folder / "log.csv").read_text().count("\n") == meta["samples"] + 1
    assert lg.upload_round()["sent"] == 1
    received = next(data.glob("* jeep drive"))
    assert lines(received / journal.PACKED) == got
    assert json.loads((received / "pi-drive.json").read_text())["journal"]["lines"] == len(got)


def test_a_broken_journal_never_costs_the_drive(tmp_path, monkeypatch):
    lg, vehicle = logger_for(tmp_path)

    def broken(self, line):
        raise OSError("no space left on device")

    monkeypatch.setattr(journal.Journal, "_write", broken)
    elm = lg._connect()
    threading.Timer(4, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm)
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["end_reason"] == "engine off" and meta["samples"] > 5
    assert "no space left" in meta["journal"]["error"]
    assert {"log.csv", "report.md", "report.json"} <= {p.name for p in folder.iterdir()}


def test_the_journal_can_be_turned_off(tmp_path):
    lg, vehicle = logger_for(tmp_path, journal=False)
    elm = lg._connect()
    assert lg.journal is None and elm.journal is None
    threading.Timer(3, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm)
    assert journal.find(folder) is None and "journal" not in json.loads((folder / "meta.json").read_text())


def test_a_drive_cut_off_by_a_power_loss_keeps_its_journal(tmp_path):
    lg, vehicle = logger_for(tmp_path)
    elm = lg._connect()
    drive_id, folder = lg.store.new()
    lg._journal_begin(folder, drive_id, "drive", started_at_key_on=False)
    (folder / "log.csv").write_text(
        "timestamp,elapsed_s,rpm (rpm),speed (km/h)\n"
        + "".join(f"2026-12-27T12:00:{n:02d}.000+00:00,{n}.000,800.000,0.000\n" for n in range(30)))
    for _ in range(5):
        elm.read_pid("rpm")
    lg.journal._fh.flush()
    lg.journal._fh.write('{"t":1.0,"tx":"010')  # the power went in the middle of a line
    lg.journal._fh.flush()
    lg.journal._fh = None                       # nothing was closed
    (done,) = lg.store.recover()
    assert json.loads((done / "meta.json").read_text())["recovered"] is True
    got = lines(done / journal.FILE)
    assert got[0]["drive_id"] == drive_id and sum("010C" in d.get("tx", "") for d in got) == 5


def test_a_reopened_adapter_keeps_writing_to_the_same_journal(tmp_path):
    lg, vehicle = logger_for(tmp_path)
    elm = lg._connect()
    drive_id, folder = lg.store.new()
    lg._journal_begin(folder, drive_id, "drive")

    def unplugged(data):
        raise TransportError("the adapter was unplugged")

    elm.transport.write = unplugged
    lg._recover_adapter(elm)
    elm.read_pid("rpm")
    lg._journal_end(folder, "engine off")
    got = lines(folder / journal.PACKED)
    assert [d["what"] for d in got if d.get("ev") == "adapter"] == ["opened", "reopened"]
    assert any(d.get("at") == "write" for d in got)
    assert got[-2]["ev"] == "logger" and "010C" in got[-3]["tx"]


def test_the_receiver_takes_the_journal_file_names():
    from wrangler_obd import sync

    assert sync.FILE_NAME.match(journal.FILE) and sync.FILE_NAME.match(journal.PACKED)
    assert receiver  # the receiver files whatever the drive's folder holds; nothing to change there


def test_the_packed_journal_is_plain_gzip(tmp_path):
    j = journal.Journal()
    j.open(tmp_path / journal.FILE)
    j.event("hello")
    j.close()
    packed = journal.pack(tmp_path)
    text = gzip.decompress(packed.read_bytes()).decode()
    assert [json.loads(line).get("ev") for line in text.splitlines()] == [None, "hello", "clock"]
