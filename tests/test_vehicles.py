"""Vehicle profiles: the Jeep stays the default, the Trax gets its own name, folder and readings."""

import json

import pytest

from wrangler_obd import Elm327, SimulatedTransport, SimulatedVehicle, extras, report, scan, vehicles
from wrangler_obd.app import App, default_data_dir
from wrangler_obd.cli import main


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def sim_elm():
    clock = Clock()
    e = Elm327(SimulatedTransport(SimulatedVehicle(clock=clock, seed=1)))
    e.connect()
    clock.t = 200  # warm: coolant 96 °C, simulated fluids at 86 °C
    return e


def test_jeep_is_the_default():
    v = vehicles.current()
    assert v.key == "jeep" and v.transmission == 0x7E1 and v.drive_label == "jeep drive"
    assert extras.active() is extras.EXTRAS
    assert default_data_dir().name == "jeep-data"


def test_unknown_vehicle_is_refused():
    with pytest.raises(ValueError):
        vehicles.use("pinto")
    assert vehicles.current().key == "jeep"


def test_trax_profile_reads_its_own_transmission_computer():
    vehicles.use("trax")
    elm = sim_elm()
    found = {x["key"]: x for x in extras.probe(elm)}
    # Only the Trax candidates are asked for: none of the Jeep's Chrysler items. The simulator
    # answers the fluid temperature and the front-left tire (on 641).
    assert set(found) == {"trans_temp", "tire_fl"}
    assert found["tire_fl"]["value"] == 230 and found["tire_fl"]["request"].startswith("241 ")
    assert found["trans_temp"]["request"] == "7E2 221940" and found["trans_temp"]["value"] == 86
    assert found["trans_temp"]["confirmed"] is False
    assert scan.address("trans") == 0x7E2 and scan.address("engine") == 0x7E0
    doc = report.build_report(elm)
    assert doc["vehicle"]["description"].startswith("2019 Chevrolet Trax")
    assert "Transmission fluid temperature (22 1940)" in report.to_markdown(doc)


def test_cli_vehicle_option(tmp_path):
    out = tmp_path / "health"
    assert main(["--sim", "--vehicle", "trax", "report", "--out", str(out)]) == 0
    doc = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert "Trax" in doc["vehicle"]["description"]


def test_trax_app_keeps_its_own_folder_and_title(tmp_path):
    vehicles.use("trax")
    assert default_data_dir().name == "trax-data"
    app = App(tmp_path / "trax-data")
    state = app.state()
    assert state["app"] == {"title": "Trax Diagnostics", "vehicle": "trax", "name": "Trax", "pi_host": "trax-pi",
                            "survey": False}
    assert app.settings()["tire_in"] == app.settings()["pcm_tire_in"]  # no speed correction by default
    assert app.speed_factor() == pytest.approx(1.0)
    assert app.make_zip().name.startswith("trax-data ")


def test_jeep_app_state_is_unchanged(tmp_path):
    app = App(tmp_path / "jeep-data")
    assert app.state()["app"] == {"title": "Wrangler Diagnostics", "vehicle": "jeep", "name": "Jeep", "pi_host": "wrangler-pi",
                                  "survey": True}
    assert app.settings()["tire_in"] == 32.1
