"""The OBDb readings added 12/21: signed values, read rates, the Trax tire module's reply address."""

import json

from collections import Counter

from wrangler_obd import Elm327, SimulatedTransport, SimulatedVehicle, extras, vehicles
from wrangler_obd.monitor import Monitor


def _get(entries, key):
    return next(e for e in entries if e.key == key)


def test_converter_slip_is_signed():
    slip = _get(extras.EXTRAS, "tc_slip")
    assert slip.decode([0x01, 0xC1]) == 449          # the 12/15 sample
    assert slip.decode([0xFF, 0x38]) == -200
    assert _get(extras.TRAX, "tc_slip").decode([0xFF, 0xF8]) == -1.0
    assert _get(extras.EXTRAS, "odometer").decode([0x80, 0x00]) is not None  # unsigned stays unsigned


def test_trax_input_speed_and_slip_add_up_to_the_engine_speed():
    """Raw answers of the 12/28 idle (read a moment apart): engine speed, input speed, slip."""
    speed, slip = _get(extras.TRAX, "input_speed"), _get(extras.TRAX, "tc_slip")
    for engine, turbine, slipping in ((914.25, "1950", "02CF"), (746.0, "1463", "02A1"), (750.25, "1518", "02AA"),
                                      (732.0, "1546", "01D9"), (736.5, "15BD", "014C")):
        assert abs(engine - speed.decode(bytes.fromhex(turbine)) - slip.decode(bytes.fromhex(slipping))) < 15
    assert speed.decode([0xAF, 0xC8]) == 5625  # above 4,096 rpm it does not turn negative


def test_jeep_values_from_the_12_15_drive():
    assert _get(extras.EXTRAS, "fuel_mass_cyl1").decode([0x03, 0xF4]) == 1012 / 64
    assert _get(extras.EXTRAS, "fuel_req_cyl1").decode([0x03, 0x78]) == 888 / 64
    assert _get(extras.EXTRAS, "map_fine").decode([0x00, 0xBE]) == 38.0
    assert round(_get(extras.EXTRAS, "baro_fine").decode([0x01, 0xE9]), 1) == 97.8
    miles = _get(extras.EXTRAS, "odometer").decode([0x33, 0xC5]) / 1.609344
    assert round(miles) == 108_569


def test_injector_pulse_is_two_bytes_logged_raw():
    keys = [e.key for e in extras.EXTRAS if e.key.startswith("injector")]
    assert keys == [f"injector_raw_cyl{n}" for n in range(1, 7)]
    inj = _get(extras.EXTRAS, "injector_raw_cyl1")
    assert inj.nbytes == 2 and inj.unit == "count" and inj.decode([0x02, 0x45]) == 0x0245


def test_every_new_entry_is_unconfirmed():
    assert not any(e.confirmed for e in extras.EXTRAS + extras.TRAX)


def test_fuel_mass_is_read_often_and_the_odometer_rarely():
    found = extras.EXTRAS
    reads = Counter(e.key for n in range(1, 301) for e in extras.due(found, n))
    assert reads["fuel_mass_cyl1"] == 300 and reads["fuel_mass_cyl2"] == reads["map_fine"] == 60
    assert reads["trans_temp_b010"] == reads["oil_temp_0121"] == 12 and reads["odometer"] == 1
    assert max(len(extras.due(found, n)) for n in range(1, 300)) <= 9   # spread out
    assert extras.due(found, 0) == found                                    # even a short drive has them all


def _sim():
    elm = Elm327(SimulatedTransport(SimulatedVehicle(seed=1)))
    elm.connect()
    return elm


def test_jeep_probe_finds_the_new_items():
    elm = _sim()
    found = {x["key"]: x for x in extras.probe(elm)}
    assert {"fuel_mass_cyl1", "injector_raw_cyl1", "odometer", "map_fine", "tc_slip"} <= set(found)
    assert found["tc_slip"]["value"] == -200 and found["tc_slip"]["confirmed"] is False


def test_trax_tire_module_answers_on_641_and_the_adapter_is_set_back():
    vehicles.use("trax")
    elm = _sim()
    sent = []
    write = elm.transport.write
    elm.transport.write = lambda data: (sent.append(data.decode().strip()), write(data))[1]
    found = {x["key"]: x for x in extras.probe(elm)}
    assert found["tire_fl"]["value"] == 230
    assert "ATCRA641" in sent and sent[sent.index("ATCRA641") + 1:].count("ATCRA") == 1
    assert elm.transport.cra is None and elm.transport.header == 0x7DF
    # Without the reply address the module is never heard.
    with elm.ecu(0x241):
        assert elm.read_data(0x22, 0x5005) is None


def test_a_drive_logs_the_new_columns(tmp_path):
    elm = _sim()
    m = Monitor(elm, tmp_path / "drive")
    m.start()
    import time
    deadline = time.time() + 20
    while m.count < 25 and time.time() < deadline:
        time.sleep(0.05)
    m.stop()
    m.join(60)
    header = (tmp_path / "drive" / "log.csv").read_text(encoding="utf-8").splitlines()[0]
    for col in ("x_fuel_mass_cyl1 (mg)", "x_injector_raw_cyl1 (count)", "x_tc_slip (rpm)", "x_odometer (km)"):
        assert col in header
    rows = [r.split(",") for r in (tmp_path / "drive" / "log.csv").read_text(encoding="utf-8").splitlines()]
    i = rows[0].index("x_fuel_mass_cyl1 (mg)")
    assert sum(1 for r in rows[1:] if len(r) > i and r[i]) >= 5
    doc = json.loads((tmp_path / "drive" / "report.json").read_text(encoding="utf-8"))
    assert doc
