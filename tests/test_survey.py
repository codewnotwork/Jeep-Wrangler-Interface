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
    assert state["obd"]["mode01"] and state["bus"]["frames"] == 3 and "1A0" in state["bus"]["ids"]
    mods = state["modules"]
    assert set(mods) >= {"740", "7E0"}
    assert mods["740"]["resp"] == "748" and mods["740"]["items"]["22:1234"]
    assert mods["740"]["done"]["21"] and "21:00" not in mods["740"]["items"]
    assert "21:2D" in mods["7E0"]["items"] and "22:022A" in mods["7E0"]["items"]
    assert mods["7E0"]["ident"]  # 1A answers
    names = {p.name for p in folder.iterdir()}
    assert {"survey-catalog.json", "survey-drive.json", "survey-context.csv", "report.md", "bus-listen.txt"} <= names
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
    m["next"]["22"] = 0x1000
    m["items"] = {"21:01": "00"}
    text = survey.progress_text(state)
    assert "addresses 64/248" in text and "items asked 4,352/65,792" in text and "1 answered" in text
