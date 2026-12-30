"""The Pi side of the hidden-item watch (itemwatch.py): which items it reads, and what it learns about them."""

import csv
import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from wrangler_obd import carlogger, decoder, itemwatch, survey
from wrangler_obd.elm327 import Elm327, ElmError
from wrangler_obd.monitor import Monitor
from wrangler_obd.simulator import SimulatedTransport, SimulatedVehicle

#: The engine computer items the simulator answers (B0xx only after a wake-up, like the truck).
SIM_ITEMS = ["21:2D", "22:0200", "22:022A", "22:9E20", "22:B000", "22:B010", "22:B012", "22:B013", "22:B015"]


def write_survey(data_dir, modules):
    """A survey state that found these items: {"7E0": ("7E8", ["22:B010", ...]), ...}."""
    state = survey.new_state()
    for req, (resp, items) in modules.items():
        state["modules"][req] = {"resp": resp, "items": {k: "00" for k in items}}
    path = Path(data_dir) / "survey" / "state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


class Clock:
    """A clock moved by hand."""

    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ScriptedElm:
    """An adapter that gives each request the next answer in its script, and remembers what it was sent."""

    fast = True

    def __init__(self, script):
        self.script = script
        self.asked, self.commands = [], []

    def query(self, cmd, timeout=None):
        self.asked.append(cmd)
        answer = self.script[cmd].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def query_one(self, module, request):
        return self.query(request + "1")

    def command(self, cmd, timeout=None):
        self.commands.append(cmd)
        return "OK"

    @contextmanager
    def ecu(self, address):
        self.commands.append(f"ATSH{address:03X}")
        try:
            yield
        finally:
            self.commands.append("ATSH7DF")


def sim_elm(clock):
    elm = Elm327(SimulatedTransport(SimulatedVehicle(clock=clock, seed=3)))
    elm.connect()
    elm.fast = True
    return elm


def test_items_come_from_the_survey_and_new_ones_join_later(tmp_path):
    write_survey(tmp_path, {"7E0": ("7E8", ["22:B010", "21:2D"]), "784": ("785", ["21:01"]), "01C": ("514", [])})
    watch = itemwatch.ItemWatch(tmp_path)
    assert watch.keys == ["784 21:01", "7E0 21:2D", "7E0 22:B010"]
    assert watch.resp == {"784": "785", "7E0": "7E8"}
    assert all(watch.state["items"][k]["s"] == "new" for k in watch.keys)
    assert itemwatch.ItemWatch(tmp_path, modules=["7e0"]).keys == ["7E0 21:2D", "7E0 22:B010"]

    watch.state["items"]["7E0 22:B010"].update(s="moving", n=5)
    watch.save()
    write_survey(tmp_path, {"7E0": ("7E8", ["22:B010", "21:2D", "22:B012"]), "784": ("785", ["21:01"])})
    again = itemwatch.ItemWatch(tmp_path)
    assert again.state["items"]["7E0 22:B010"]["n"] == 5 and again.state["items"]["7E0 22:B010"]["s"] == "moving"
    assert again.state["items"]["7E0 22:B012"]["s"] == "new" and len(again.keys) == 4


def test_logger_reads_items_only_once_the_survey_has_found_some(tmp_path):
    cfg = {**carlogger.DEFAULTS, "data_dir": str(tmp_path)}
    assert cfg["item_watch"] is True and cfg["item_watch_per_pass"] == 10
    assert itemwatch.ItemWatch.for_logger(cfg) is None  # no survey yet: drives are logged as before
    write_survey(tmp_path, {"7E0": ("7E8", ["22:B010"])})
    assert itemwatch.ItemWatch.for_logger(cfg).keys == ["7E0 22:B010"]
    assert itemwatch.ItemWatch.for_logger({**cfg, "item_watch": False}) is None
    assert itemwatch.ItemWatch.for_logger({**cfg, "item_watch_modules": ["784"]}) is None


def test_damaged_state_starts_over(tmp_path):
    path = tmp_path / "itemwatch" / "state.json"
    path.parent.mkdir()
    path.write_text("{not json", encoding="utf-8")
    assert itemwatch.load_state(path) == itemwatch.new_state()
    path.write_text('{"schema": "something else", "items": {}}', encoding="utf-8")
    assert itemwatch.load_state(path) == itemwatch.new_state()


def watch_with(tmp_path, statuses, per_pass=3):
    """A watch over items with these statuses, in this order: e.g. {"new": 4, "moving": 3}."""
    items = [f"22:{0x1000 + i:04X}" for i in range(sum(statuses.values()))]
    write_survey(tmp_path, {"7E0": ("7E8", items)})
    watch = itemwatch.ItemWatch(tmp_path, per_pass=per_pass)
    kinds = [s for s, n in statuses.items() for _ in range(n)]
    for key, s in zip(watch.keys, kinds):
        watch.state["items"][key]["s"] = s
    watch.passes = 1
    return watch


def kinds(watch, picked):
    return sorted(watch.state["items"][k]["s"] for k in picked)


def test_each_pass_screens_some_items_and_rereads_the_moving_ones(tmp_path):
    watch = watch_with(tmp_path / "a", {"new": 4, "unsure": 2, "moving": 3, "still": 3, "dropped": 2})
    assert kinds(watch, watch.pick()) == ["moving", "new", "new"]
    watch.passes = itemwatch.STILL_EVERY  # now and then one place goes to a still item
    assert kinds(watch, watch.pick()) == ["moving", "new", "still"]

    # A kind with too few items leaves its places to the others.
    for folder, statuses, expected in (("b", {"moving": 5, "still": 2}, ["moving"] * 3),
                                       ("c", {"moving": 1, "still": 5}, ["moving", "still", "still"]),
                                       ("d", {"new": 5}, ["new"] * 3),
                                       ("e", {"dropped": 3}, [])):
        other = watch_with(tmp_path / folder, statuses)
        assert kinds(other, other.pick()) == expected


def test_moving_items_take_turns_and_screening_favours_items_not_read_this_drive(tmp_path):
    watch = watch_with(tmp_path / "a", {"moving": 5})
    for i, key in enumerate(watch.keys):
        watch.state["items"][key]["lt"] = 10 - i  # the last one was asked longest ago
    assert watch.pick() == [watch.keys[4], watch.keys[3], watch.keys[2]]

    watch = watch_with(tmp_path / "b", {"unsure": 4})
    watch.drive = 2
    e = [watch.state["items"][k] for k in watch.keys]
    e[0].update(ld=2, n=1)  # already read this drive
    e[1].update(ld=1, n=5)
    e[2].update(ld=1, n=2)
    e[3].update(ld=0, n=0)
    assert watch.pick() == [watch.keys[3], watch.keys[2], watch.keys[1]]


def test_items_settle_into_moving_still_and_dropped_over_two_drives(tmp_path):
    clock = Clock()
    write_survey(tmp_path, {"7E0": ("7E8", ["22:9E20", "22:B012", "22:F00D"])})
    elm = sim_elm(clock)
    watch = itemwatch.ItemWatch(tmp_path, clock=clock)
    (tmp_path / "drive1").mkdir()
    watch.start(tmp_path / "drive1")
    for i in range(4):
        watch.read_some(elm, i * 0.5)
        clock.t += 0.5
    summary = watch.finish()
    items = watch.state["items"]
    assert items["7E0 22:B012"]["s"] == "moving"  # engine rpm x 4 in the simulator: changes every read
    assert items["7E0 22:9E20"]["s"] == "unsure" and items["7E0 22:9E20"]["n"] == 4  # one drive is not enough
    assert items["7E0 22:F00D"]["s"] == "dropped" and items["7E0 22:F00D"]["why"] == "refused (31)"
    assert summary == {"file": "items.csv", "reads": 8, "items_read": 2, "errors": 0, "items": 3,
                       "new": 0, "unsure": 1, "moving": 1, "still": 0, "dropped": 1}
    with open(tmp_path / "drive1" / "items.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["elapsed_s", "module", "item", "raw"]
    assert rows[1] == ["0.000", "7E0", "22:9E20", "1234"]
    assert {r[0] for r in rows[1:]} == {"0.000", "0.500", "1.000", "1.500"} and len(rows) == 9
    assert json.loads((tmp_path / "itemwatch" / "state.json").read_text())["drives"] == 1

    again = itemwatch.ItemWatch(tmp_path, clock=clock)  # the next drive, from the saved state
    (tmp_path / "drive2").mkdir()
    again.start(tmp_path / "drive2")
    again.read_some(elm, 0.0)
    assert again.state["items"]["7E0 22:9E20"]["s"] == "still"  # read 3+ times on 2 drives, never changed
    assert again.finish()["still"] == 1 and again.state["drives"] == 2


def test_slow_and_out_of_step_answers(tmp_path):
    elm = ScriptedElm({
        "22B0101": [[[0x7F, 0x22, 0x78]]], "22B010": [[[0x62, 0xB0, 0x10, 0x21, 0x62]]],  # busy, answer coming
        "22B0121": [[[0x62, 0xB0, 0x10, 0x21, 0x62]]], "22B012": [[[0x62, 0xB0, 0x12, 0x0B, 0xB8]]],  # late B010 reply
    })
    assert itemwatch.ask(elm, "22B010") == ("ok", [0x21, 0x62], True)
    assert itemwatch.ask(elm, "22B012") == ("ok", [0x0B, 0xB8], False)
    assert elm.asked == ["22B0101", "22B010", "22B0121", "22B012"]

    write_survey(tmp_path, {"7E0": ("7E8", ["22:B010"])})
    watch = itemwatch.ItemWatch(tmp_path)
    watch.start(tmp_path)
    elm.script.update({"22B0101": [[[0x7F, 0x22, 0x78]]], "22B010": [[[0x62, 0xB0, 0x10, 0x21, 0x62]]]})
    watch.read_some(elm, 1.5)
    watch.finish()
    e = watch.state["items"]["7E0 22:B010"]
    assert e["s"] == "dropped" and e["why"] == "slow to answer" and e["last"] == "2162"
    assert (tmp_path / "items.csv").read_text(encoding="utf-8").splitlines()[1] == "1.500,7E0,22:B010,2162"
    assert elm.commands[:2] == ["ATSH7E0", "3E011"] and elm.commands[-1] == "ATSH7DF"
    assert watch.pick() == []  # never asked again


def test_adapter_errors_cost_the_rest_of_a_pass_not_the_drive(tmp_path):
    write_survey(tmp_path, {"7E0": ("7E8", ["22:B010", "22:B012"])})
    watch = itemwatch.ItemWatch(tmp_path, per_pass=2)
    watch.start(tmp_path)
    elm = ScriptedElm({"22B0101": [ElmError("CAN ERROR")] * 3, "22B0121": [[[0x62, 0xB0, 0x12, 0x01]]] * 2})
    for i in range(4):
        watch.read_some(elm, float(i))
    summary = watch.finish()
    assert watch.state["items"]["7E0 22:B010"]["s"] == "dropped" and watch.state["items"]["7E0 22:B010"]["why"] == "error"
    assert summary["errors"] == 3 and summary["reads"] == 2  # B012 was left for later on the passes that failed
    assert elm.asked == ["22B0101", "22B0121", "22B0101", "22B0101", "22B0121"]


def test_nothing_is_dropped_while_the_module_answers_nothing(tmp_path):
    write_survey(tmp_path, {"7E0": ("7E8", ["22:B010", "22:B012"])})
    watch = itemwatch.ItemWatch(tmp_path, per_pass=2)
    watch.start(tmp_path)
    elm = ScriptedElm({"22B0101": [[]] * 5, "22B0121": [[]] * 5})  # key off, say: no answers at all
    for i in range(5):
        watch.read_some(elm, float(i))
    assert watch.finish()["new"] == 2
    assert [watch.state["items"][k]["f"] for k in watch.keys] == [5, 5]


def test_other_modules_get_their_reply_address_and_flow_control():
    elm = ScriptedElm({})
    with itemwatch.talk(elm, 0x784, 0x785):
        pass
    assert elm.commands == ["ATSH784", "ATCRA785", "ATFCSH784", "ATFCSD300000", "ATFCSM1", "ATFCSM0", "ATCRA", "ATSH7DF"]
    elm.commands.clear()
    with itemwatch.talk(elm, 0x7E0, 0x7E8):
        pass
    assert elm.commands == ["ATSH7E0", "ATSH7DF"]


def test_a_fault_in_the_watch_does_not_end_the_drive(tmp_path):
    write_survey(tmp_path, {"7E0": ("7E8", ["22:B010"])})
    watch = itemwatch.ItemWatch(tmp_path)

    def broken(elm, t):
        raise KeyError("a bug")

    watch.read_some = broken
    elm = Elm327(SimulatedTransport(SimulatedVehicle(seed=5)))
    elm.connect()
    monitor = Monitor(elm, tmp_path / "run", items=watch)
    monitor.start()
    time.sleep(0.6)
    monitor.stop()
    monitor.join(20)
    assert monitor.error is None
    doc = json.loads((tmp_path / "run" / "report.json").read_text(encoding="utf-8"))
    assert doc["item_watch"]["error"] == "KeyError('a bug')" and doc["log"]["samples"] > 3
    assert (tmp_path / "itemwatch" / "state.json").exists()


class FastTruck(SimulatedVehicle):
    """The simulator at 20 times real speed, with an ignition. Engine rpm and road speed step through
    levels of their own, so no other reading moves with either one, and a pass's readings and items
    see the same level (in the plain simulator many readings follow one smooth driving pattern)."""

    def __init__(self):
        start = time.monotonic()
        super().__init__(clock=lambda: start + (time.monotonic() - start) * 20, seed=4)
        self.engine_off = False

    def values(self):
        v = super().values()
        t = self.elapsed()
        v["rpm"] = 0.0 if self.engine_off else 700.0 + 150 * (int(t / 1.5) % 12)
        v["speed"] = 0.0 if self.engine_off else 8.0 * (int(t / 2.5) % 10)  # 0-72 km/h: gears 1 to 4
        return v


def test_logger_reads_items_on_a_drive_and_the_pc_works_out_what_they_are(tmp_path):
    data_dir = tmp_path / "pi"
    write_survey(data_dir, {"7E0": ("7E8", SIM_ITEMS)})
    vehicle = FastTruck()
    cfg = {**carlogger.DEFAULTS, "data_dir": str(data_dir), "token": "test-token", "pc_hosts": ["127.0.0.1"],
           "receiver_port": 1, "led": False, "engine_off_s": 1, "min_drive_s": 1, "survey": False,
           "item_watch_per_pass": len(SIM_ITEMS)}
    lg = carlogger.CarLogger(cfg, open_elm=lambda: Elm327(SimulatedTransport(vehicle)),
                             power=carlogger.NoPowerBoard(), poweroff=lambda: None)
    lg.uploader.discover = lambda wait_s=2.0: []
    elm = lg._connect()
    threading.Timer(3, lambda: setattr(vehicle, "engine_off", True)).start()
    folder = lg.record(elm)
    assert folder is not None and (folder / "items.csv").exists()
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    watch = report["item_watch"]
    assert watch["reads"] > 100 and watch["items"] == len(SIM_ITEMS) and watch["errors"] == 0
    assert watch["moving"] >= 3 and watch["dropped"] == 0
    assert (data_dir / "itemwatch" / "state.json").exists()

    doc = decoder.analyse(folder.parent)  # what the PC does once the drive has been sent
    assert doc["reads_without_a_log_row"] == 0 and doc["items_seen"] == len(SIM_ITEMS)
    found = {r["item"]: r for r in doc["items"]}
    rpm = found["7E0 22:B012"]
    assert rpm["class"] == "match" and rpm["best"]["signal"] == "rpm" and rpm["best"]["formula"] == "AB / 4"
    speed = found["7E0 22:B013"]
    assert speed["class"] == "match" and (speed["best"]["unit"], speed["best"]["formula"]) == ("mph", "AB / 128")
    gear = found["7E0 22:B015"]
    assert gear["class"] == "state" and [g["value"] for g in gear["state"]["groups"]] == [1, 2, 3, 4]
    assert found["7E0 22:9E20"]["class"] == "still"
