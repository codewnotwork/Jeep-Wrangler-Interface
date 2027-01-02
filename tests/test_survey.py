import json

from wrangler_obd import carlogger, survey
from wrangler_obd.elm327 import Elm327
from wrangler_obd.simulator import SimulatedTransport, SimulatedVehicle


class ParkedVehicle(SimulatedVehicle):
    """Engine running, truck not moving (the sweep only sends while stopped)."""

    def __init__(self):
        super().__init__(seed=2)
        self.moving = False

    def values(self):
        v = super().values()
        v["rpm"] = max(v["rpm"], 700.0)
        v["speed"] = 40.0 if self.moving else 0.0
        return v


def connected(vehicle):
    elm = Elm327(SimulatedTransport(vehicle))
    elm.connect()
    return elm


def test_headed_replies_reads_positive_and_negative_answers():
    raw = "7E8037E00AAAAAAAA\n748037F22310000\n1A00800123456789ABBC"
    got = survey.headed_replies(raw, "22F190")
    assert got == [(0x748, "neg", "31")]
    assert survey.headed_replies(raw, "3E00") == [(0x7E8, "ok", "00AA")]


def test_survey_maps_modules_then_watches(tmp_path, monkeypatch):
    monkeypatch.setattr(survey, "SWEEP_FIRST", 0x738)
    monkeypatch.setattr(survey, "SWEEP_LAST", 0x7E7)
    monkeypatch.setattr(survey, "LAST_22", 0x12FF)
    vehicle = ParkedVehicle()
    elm = connected(vehicle)
    elm.transport.bus_frames = []  # the Jeep's port carries none of its own traffic
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({**survey.new_state(), "sweep_next": 0x738}))

    folder = tmp_path / "drive1"
    folder.mkdir()
    holder = {}
    job = survey.Survey(elm, state_path, folder, keep_going=lambda: holder["job"].state["stage"] != "watch",
                        listen_s=1.0)
    holder["job"] = job
    reason = job.run(lambda ctx: True)
    assert reason == "stopped"
    state = json.loads(state_path.read_text())
    assert state["stage"] == "watch"
    assert state["obd"]["mode01"] and state["bus"]["frames"] == 0
    mods = state["modules"]
    assert set(mods) >= {"740", "7E0"}
    assert mods["740"]["resp"] == "748" and mods["740"]["items"]["22:1234"]
    assert mods["740"]["done"]["21"] and "21:00" not in mods["740"]["items"]
    assert "21:2D" in mods["7E0"]["items"] and "22:022A" in mods["7E0"]["items"]
    assert mods["7E0"]["ident"]  # 1A answers
    names = {p.name for p in folder.iterdir()}
    assert {"survey-catalog.json", "survey-drive.json", "survey-context.csv", "report.md"} <= names
    assert "Modules found" in (folder / "report.md").read_text(encoding="utf-8")

    # The next drive re-reads everything; three passes finish the survey.
    folder2 = tmp_path / "drive2"
    folder2.mkdir()
    job2 = survey.Survey(elm, state_path, folder2, keep_going=lambda: holder["job2"].state["watch_passes"] < 3,
                         listen_s=1.0)
    holder["job2"] = job2
    job2.run(lambda ctx: True)
    state = json.loads(state_path.read_text())
    assert state["stage"] == "done" and not survey.work_left(state)
    p1 = json.loads((folder2 / "watch-pass-01.json").read_text())
    assert p1["scans"]["740-items"]["items"]["22:1234"]
    summary = carlogger.hunt_summary([json.loads((folder2 / f"watch-pass-0{n}.json").read_text()) for n in (1, 2, 3)])
    assert summary["passes"] == 3


def test_sweep_waits_while_moving(tmp_path, monkeypatch):
    monkeypatch.setattr(survey, "SWEEP_LAST", 0x70F)
    vehicle = ParkedVehicle()
    vehicle.moving = True
    elm = connected(vehicle)
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps({**survey.new_state(), "stage": "map", "sweep_mode": "all",
                                      "bus": {"ids": {}}}))
    folder = tmp_path / "d"
    folder.mkdir()
    calls = {"n": 0}

    def keep_going():
        calls["n"] += 1
        return calls["n"] < 4

    survey.Survey(elm, state_path, folder, keep_going=keep_going).run(lambda ctx: True)
    state = json.loads(state_path.read_text())
    assert state["sweep_next"] == survey.SWEEP_FIRST  # nothing sent while moving
    vehicle.moving = False
    calls["n"] = 0
    survey.Survey(elm, state_path, folder, keep_going=keep_going).run(lambda ctx: True)
    assert json.loads(state_path.read_text())["sweep_next"] > survey.SWEEP_FIRST


def test_logger_spends_a_drive_on_the_survey(tmp_path, monkeypatch):
    import threading

    monkeypatch.setattr(survey, "SWEEP_LAST", 0x70F)
    vehicle = ParkedVehicle()
    config = {**carlogger.DEFAULTS, "data_dir": str(tmp_path / "pi"), "token": "t", "pc_hosts": ["127.0.0.1"],
              "receiver_port": 1, "led": False, "survey": True, "survey_listen_s": 1}
    lg = carlogger.CarLogger(config, open_elm=lambda: Elm327(SimulatedTransport(vehicle)),
                             power=carlogger.NoPowerBoard(), poweroff=lambda: None)
    assert lg._survey_wanted()
    elm = lg._connect()
    threading.Timer(2, lg.quit.set).start()
    folder = lg.survey(elm)
    meta = json.loads((folder / "meta.json").read_text())
    assert meta["kind"] == "full data survey"
    assert (folder / "survey-catalog.json").exists() and lg.store.pending() == [folder]


def test_progress_text_counts_items_asked():
    state = survey.new_state()
    state["stage"] = "map"
    state["sweep_next"] = survey.SWEEP_FIRST + 64
    m = survey._module(state, 0x7E0, 0x7E8)
    m["done"]["21"] = True
    m["b22"] = {"probe": 256, "live": [0x02, 0xB0]}  # blocks found; the first one read
    m["next"]["22"] = 256
    m["items"] = {"21:01": "00"}
    text = survey.progress_text(state)
    asked = 256 + 256 * len(survey.BLOCK_PROBES) + 256  # service 21, the block test, and block 02
    assert "addresses 64/2048" in text and f"items asked {asked:,}/" in text and "1 answered" in text


def test_first_version_survey_is_carried_forward(tmp_path, monkeypatch):
    """A finished v1 survey keeps what it found, sweeps the addresses it skipped, and
    asks service 22 again with a wake-up first (the truck's B0xx block needs one)."""
    monkeypatch.setattr(survey, "SWEEP_FIRST", 0x6F8)
    monkeypatch.setattr(survey, "BLOCK_PROBES", (0x00, 0x10))
    v1 = survey.new_state()
    v1.pop("sweep_skip")
    v1.update(schema="wrangler-survey/1", stage="watch", watch_passes=1, sweep_mode="all", bus={"ids": {}},
              sweep_next=0x7F8)
    m = survey._module(v1, 0x7E0, 0x7E8)
    m.pop("b22")
    m["done"] = {"ident": True, "21": True, "22": True}
    m["next"] = {"21": 256, "22": 65536}
    m["items"] = {"21:2D": "00"}
    m["refused"] = {"22:B010": "12", "21:99": "22"}
    state_path = tmp_path / "state.json"
    state_path.write_text(json.dumps(v1))

    state = survey.load_state(state_path)
    assert state["schema"] == survey.SCHEMA and state["stage"] == "map" and state["watch_passes"] == 0
    assert state["sweep_skip"] == [[0x700, 0x7F7]] and state["sweep_next"] == 0x6F8
    mod = state["modules"]["7E0"]
    assert mod["items"] == {"21:2D": "00"} and mod["refused"] == {"21:99": "22"} and not mod["done"]["22"]

    elm = connected(ParkedVehicle())
    folder = tmp_path / "d"
    folder.mkdir()
    holder = {}
    job = survey.Survey(elm, state_path, folder, keep_going=lambda: holder["job"].state["stage"] != "watch")
    holder["job"] = job
    job.run(lambda ctx: True)
    state = json.loads(state_path.read_text())
    assert state["stage"] == "watch"
    mod = state["modules"]["7E0"]
    assert 0xB0 in mod["b22"]["live"]
    assert mod["items"]["22:B010"] and len(mod["items"]["21:2D"]) == 16  # asked again, in full
    assert all(not (0x700 <= int(k, 16) <= 0x7F7) for k in state["modules"] if k not in ("7E0", "740", "7E1"))


def test_talker_wakes_the_module_first():
    vehicle = ParkedVehicle()
    elm = connected(vehicle)
    with survey.Talker(elm, 0x7E0, 0x7E8) as t:
        assert t.ask("22B010")[0] == "ok"
    assert 0x7E0 in elm.transport.woken


class ShyModuleTransport(SimulatedTransport):
    """A module at 7B9 that answers identify (1A 87) on 531, and only from the second try."""

    def __init__(self, vehicle):
        super().__init__(vehicle)
        self.modules[0x7B9] = 0x531
        self.asked = {}

    def _handle(self, cmd):
        if cmd.startswith("1A87") and self.header in (0x7B9, 0x7F0, 0x7F8):
            self.asked[self.header] = self.asked.get(self.header, 0) + 1
            if self.header != 0x7B9 or self.asked[self.header] < 2:
                return "NO DATA"
        return super()._handle(cmd)


def test_scan_tool_addresses_are_asked_again(tmp_path, monkeypatch):
    monkeypatch.setattr(survey, "RECHECK_GAP_S", 0.01)
    vehicle = ParkedVehicle()
    transport = ShyModuleTransport(vehicle)
    elm = Elm327(transport)
    elm.connect()
    state_path = tmp_path / "state.json"
    old = {**survey.new_state(), "stage": "map", "sweep_mode": "all", "bus": {"ids": {"620": {}}},
           "sweep_next": survey.SWEEP_LAST + 1}
    del old["recheck"]  # a state saved before the recheck existed
    old["modules"]["7E0"] = {"resp": "7E8", "found_by": [], "ident": {}, "dtcs": {}, "items": {}, "refused": {},
                             "next": {"21": 0, "22": 0}, "done": {"ident": True, "21": True, "22": True},
                             "notes": [], "b22": {"probe": 256, "live": []}}
    state_path.write_text(json.dumps(old))
    assert survey.work_left(survey.load_state(state_path))
    folder = tmp_path / "d"
    folder.mkdir()
    holder = {}
    job = survey.Survey(elm, state_path, folder,
                        keep_going=lambda: bool(survey.recheck_left(holder["job"].state)), listen_s=1.0)
    holder["job"] = job
    job.run(lambda ctx: True)
    state = json.loads(state_path.read_text())
    got = state["recheck"]
    assert set(got) == {f"{a:03X}" for a in survey.RECHECK}
    assert got["7B9"] == "ASBS: answered on 531 (try 2)"
    assert state["modules"]["7B9"]["resp"] == "531"       # mapped like any other module from here on
    assert got["7F0"].startswith("AMP: no answer") and transport.asked[0x7F0] == 3
    assert got["7F8"].startswith("HFM: no answer") and transport.asked[0x7F8] == 3
    assert got["7E0"] == "PCM: already found by the sweep"
    assert got["620"].startswith("CGW: not asked")         # carries bus traffic: never sent on
    assert transport.header == 0x7DF and transport.cra is None and not transport.headers
    assert "Scan-tool addresses asked again: 13 of 13" in (folder / "report.md").read_text(encoding="utf-8")
