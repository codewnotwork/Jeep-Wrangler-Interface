"""The search for published PIDs (pidsearch.py): what it asks, when, and what it remembers."""

import csv
import json
import time

import pytest

from wrangler_obd import extras, live, pidsearch, report_fields, vehicles
from wrangler_obd.elm327 import Elm327, ElmError
from wrangler_obd.monitor import Monitor
from wrangler_obd.pidsearch import Entry, PidSearch
from wrangler_obd.pids import PIDS
from wrangler_obd.simulator import SimulatedTransport, SimulatedVehicle
from wrangler_obd.transport import TransportError


@pytest.fixture
def trax():
    vehicles.use("trax")
    yield
    vehicles.use("jeep")


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class Car(SimulatedTransport):
    """A simulated Trax with a few more items, that keeps what it was sent."""

    def __init__(self, clock, answers=()):
        super().__init__(SimulatedVehicle(clock=clock, seed=3))
        self.answers, self.sent, self.clock, self.dead = dict(answers), [], clock, False

    def _handle(self, cmd):
        self.sent.append((self.header, cmd))
        self.clock.t += 0.02
        if self.dead and not cmd.startswith("AT"):
            return "NO DATA"
        got = self.answers.get((self.header, cmd[:6]))
        if isinstance(got, Exception):
            raise got
        if got is not None:
            return self._reply([0x62, *bytes.fromhex(cmd[2:6]), *got])
        return super()._handle(cmd)


def make(tmp_path, entries, answers=()):
    clock = Clock()
    car = Car(clock, answers)
    elm = Elm327(car)
    elm.connect()
    elm.fast = True
    car.sent.clear()
    search = PidSearch(tmp_path / "data", entries, clock=clock)
    folder = tmp_path / f"drive{search.state['drives'] + 1}"
    folder.mkdir()
    search.start(folder)
    return search, elm, car, clock, folder


def run(search, elm, clock, seconds, speed=0.0):
    end = clock.t + seconds
    while clock.t < end:
        search.read_some(elm, clock.t, speed)
        clock.t += 0.5


def asked(car):
    return [(h, c[:6]) for h, c in car.sent if c[:2] == "22"]


# -- the list ------------------------------------------------------------------------


def test_every_entry_is_read_only_whole_and_there_once():
    entries = pidsearch.trax_entries()
    for e in entries:
        live.check(e.request)
        assert e.request[:2] in ("01", "09", "1A", "21", "22") and e.module in pidsearch.MODULES
        assert len(e.request) == (6 if e.request[:2] == "22" else 4)
        assert e.source
        if e.formula and not e.formula.startswith("eq "):
            assert all(pidsearch._FORMULA.fullmatch(part) for part in e.formula.split("; ")), e
    assert len({e.key for e in entries}) == len(entries) == 4690


def test_nothing_the_logger_already_reads_is_asked_again():
    keys = {e.key for e in pidsearch.trax_entries()}
    assert not keys & {f"{x.module:03X} {x.service:02X}{x.ident:04X}" for x in extras.TRAX}
    assert not keys & {f"7E0 01{p.pid:02X}" for p in PIDS.values()}


def test_addresses_the_computers_answer_from():
    assert {m: f"{Entry(1, m, '221234').reply:03X}" for m in ("7E0", "7E2", "241", "243", "760")} == {
        "7E0": "7E8", "7E2": "7EA", "241": "641", "243": "643", "760": "768"}


def test_only_the_trax_has_a_search(tmp_path, trax):
    cfg = {"data_dir": str(tmp_path), "pid_search": True}
    assert len(PidSearch.for_logger(cfg).entries) == 4690
    assert PidSearch.for_logger({**cfg, "pid_search": False}) is None
    vehicles.use("jeep")
    assert PidSearch.for_logger(cfg) is None


def test_the_listed_formula_in_us_units():
    temp = Entry(1, "7E0", "221154", "Oil temperature", "0:8*1+-40 celsius")
    assert pidsearch.by_formula(temp, b"\x7e") == "186.8 °F"
    two = Entry(1, "7E0", "220001", "Slip; Flag", "0:16s*0.125+0 rpm; 23:1*1+0 yesno")
    assert pidsearch.by_formula(two, bytes.fromhex("FFF801")) == "Slip -1 rpm; Flag 1 yesno"
    assert pidsearch.by_formula(two, bytes.fromhex("FFF8")) == "Slip -1 rpm"  # shorter than listed
    assert pidsearch.by_formula(Entry(1, "7E0", "220001", "X", "eq A*2"), b"\x01") == ""


# -- asking ---------------------------------------------------------------------------


def test_each_is_asked_a_few_times_apart_and_every_answer_is_kept(tmp_path, trax):
    entries = [Entry(1, "7E2", "221942", "Output speed", "0:16*0.25+0 rpm", "list A"), Entry(1, "7E0", "229999")]
    search, elm, car, clock, folder = make(tmp_path, entries, {(0x7E2, "221942"): b"\x10\x00"})
    run(search, elm, clock, 58)
    assert asked(car) == [(0x7E2, "221942"), (0x7E0, "229999")]
    run(search, elm, clock, 200)
    summary = search.finish()
    assert summary["finished"] and summary["answering"] == 1 and summary["refused"] == 1 and summary["left"] == 0
    rows = list(csv.DictReader(open(folder / pidsearch.ANSWERS)))
    refused = [r for r in rows if r["request"] == "229999"]
    assert [r["raw"] for r in refused] == ["7F2231"] * 2  # it said twice there is no such item
    answers = [r for r in rows if r["request"] == "221942"]
    assert len(answers) >= 3 and {(r["result"], r["raw"]) for r in answers} == {("answer", "1000")}
    text = (folder / pidsearch.RESULTS).read_text()
    assert "| 221942 | Output speed | 1000 | 1024 rpm |" in text and "229999" not in text
    table = {r["request"]: r for r in csv.DictReader(open(folder / pidsearch.TABLE))}
    assert table["229999"]["status"] == "refused" and table["229999"]["refusal"] == "31 no such item"


def test_the_next_drive_carries_on(tmp_path, trax):
    entries = [Entry(1, "7E0", f"22{i:04X}") for i in range(0x9000, 0x9020)]
    search, elm, car, clock, _ = make(tmp_path, entries)
    for _ in range(3):
        search.read_some(elm, clock.t, None)
    first = asked(car)
    search.finish()
    assert 3 <= len(first) < 32
    search, elm, car, clock, _ = make(tmp_path, entries)
    assert search.summary()["left"] == 32 and search.state["drives"] == 2
    assert sum(i["n"] for i in search.state["items"].values()) == len(first)


def test_other_computers_wait_until_the_car_stands_still(tmp_path, trax):
    entries = [Entry(1, "241", "224005"), Entry(2, "7E0", "229999"), Entry(2, "7E2", "229999")]
    search, elm, car, clock, _ = make(tmp_path, entries, {(0x241, "224005"): b"\x01\x02\x03\x04"})
    run(search, elm, clock, 30, speed=50.0)
    run(search, elm, clock, 8, speed=0.0)
    run(search, elm, clock, 30, speed=None)
    assert {h for h, _ in asked(car)} == {0x7E0, 0x7E2}
    run(search, elm, clock, 15, speed=0.0)
    assert (0x241, "224005") in asked(car) and search.state["items"]["241 224005"]["ok"] == 1
    assert car.header == 0x7DF and car.cra is None  # the usual requests go out as before


def test_a_short_stop_is_enough_when_many_already_answer(tmp_path, trax):
    # Re-reading the ones that answered must not hold up those that wait for the car to stand still.
    answers = {(0x7E0, f"22{i:04X}"): b"\x01" for i in range(0x9000, 0x9100)}
    entries = [Entry(1, "7E0", request) for _, request in answers] + [Entry(2, "241", "224005")]
    search, elm, car, clock, _ = make(tmp_path, entries, {**answers, (0x241, "224005"): b"\x05"})
    run(search, elm, clock, 400, speed=50.0)
    assert search.summary()["left"] == 1 and search._reading_again
    before = {k: i["n"] for k, i in search.state["items"].items()}
    run(search, elm, clock, 300, speed=50.0)
    assert all(search.state["items"][k]["n"] > n for k, n in before.items())  # all of them in turn
    run(search, elm, clock, 40, speed=0.0)
    assert search.state["items"]["241 224005"]["ok"] >= 1


def test_a_silent_computer_is_left_alone(tmp_path, trax):
    entries = [Entry(1, "7E7", f"22{i:04X}") for i in range(0x4000, 0x4030)] + [Entry(2, "7E0", "229999")]
    search, elm, car, clock, _ = make(tmp_path, entries)
    run(search, elm, clock, 900)
    n = len([1 for h, _ in asked(car) if h == 0x7E7])
    assert 15 <= n <= 24
    assert search.status(entries[40]) == "computer silent" and search.summary()["finished"]
    assert search.summary()["computer_silent"] == 48


def test_silence_at_key_off_counts_for_nothing(tmp_path, trax):
    search, elm, car, clock, _ = make(tmp_path, [Entry(1, "7E0", f"22{i:04X}") for i in range(0x9000, 0x9010)])
    car.dead = True
    search.read_some(elm, clock.t, 0.0)
    assert asked(car)
    search.finish()
    assert all(i["n"] == 0 for i in search.state["items"].values()) and not search._module("7E0")["silent"]


def test_an_entry_that_costs_the_adapters_answer_is_dropped(tmp_path, trax):
    entries = [Entry(1, "7E0", "229000")]
    search, elm, car, clock, _ = make(tmp_path, entries, {(0x7E0, "229000"): TransportError("gone")})
    for _ in range(2):
        with pytest.raises(TransportError):
            search.read_some(elm, clock.t, 0.0)
        clock.t += 100
    search.read_some(elm, clock.t, 0.0)
    assert search.status(entries[0]) == "upset the adapter"


def test_nothing_but_a_read_can_leave(tmp_path, trax):
    search, elm, car, clock, _ = make(tmp_path, [Entry(1, "7E0", "2E1234")])
    with pytest.raises(live.Refused):
        search.read_some(elm, clock.t, 0.0)
    assert not [c for _, c in car.sent if c.startswith("2E")]


def test_a_damaged_state_starts_over(tmp_path):
    path = tmp_path / pidsearch.FOLDER / "state.json"
    path.parent.mkdir()
    path.write_text('{"schema": "wrangler-pidsearch/1"')
    assert PidSearch(tmp_path, [Entry(1, "7E0", "221234")]).state["items"] == {}


# -- in a drive -------------------------------------------------------------------------


@pytest.mark.parametrize("breaks", [False, True])
def test_a_recording_with_the_search(tmp_path, trax, breaks, monkeypatch):
    if breaks:
        monkeypatch.setattr(PidSearch, "_ask", lambda *a: 1 / 0)
    elm = Elm327(SimulatedTransport(SimulatedVehicle(seed=3)))
    elm.connect()
    search = PidSearch(tmp_path / "data", pidsearch.trax_entries())
    monitor = Monitor(elm, tmp_path / "drive", search=search)
    monitor.start()
    end = time.monotonic() + 30
    while monitor.count < 12 and time.monotonic() < end:
        time.sleep(0.05)
    monitor.stop()
    monitor.join(30)
    doc = json.loads((tmp_path / "drive" / "report.json").read_text())
    assert monitor.error is None and monitor.count >= 12
    assert not report_fields.problems(doc["pid_search"], report_fields.PidSearch)
    assert ("error" in doc["pid_search"]) == breaks
    if not breaks:
        assert doc["pid_search"]["requests"] > 0 and (tmp_path / "drive" / pidsearch.RESULTS).exists()
