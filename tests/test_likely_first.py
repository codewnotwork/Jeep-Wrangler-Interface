"""The survey reads every module's likely data before any block that looked empty (Trax, 12/30)."""

import json

import pytest

from wrangler_obd import survey, vehicles
from wrangler_obd.elm327 import Elm327
from wrangler_obd.simulator import SimulatedTransport
from test_survey import ParkedVehicle

ITEMS = {0x241: {0x0001, 0x0108, 0x0280}, 0x7E0: {0x0200, 0x0201, 0x0205}, 0x7E2: {0x0138}}


class Trax(SimulatedTransport):
    """Three modules that give a few two-byte service 22 items and refuse the rest."""

    def __init__(self):
        super().__init__(ParkedVehicle())
        self.modules.update({0x241: 0x641, 0x7E2: 0x7EA})
        self.asked = []

    def _handle(self, cmd):
        if self.header not in ITEMS or cmd.startswith(("AT", "01", "09")):
            return super()._handle(cmd)
        if cmd.startswith("22") and len(cmd) in (6, 7):
            self.asked.append((self.header, int(cmd[2:6], 16)))
            if self.asked[-1][1] in ITEMS[self.header]:
                return f"62{cmd[2:6]}1234"
        return "7E" if cmd.startswith("3E01") else f"7F{cmd[:2]}12"


@pytest.fixture
def trax(monkeypatch):
    before = vehicles.current().key
    vehicles.use("trax")
    monkeypatch.setattr(survey, "LAST_22", 0x05FF)
    yield
    vehicles.use(before)


def start(tmp_path):
    state = {**survey.new_state(), "stage": "map", "sweep_mode": "all", "sweep_next": survey.SWEEP_LAST + 1,
             "places": {p: {"result": "done"} for p in survey.OTHER_PLACES if p != "together"}}
    for req, resp in ((0x241, 0x641), (0x7E0, 0x7E8), (0x7E2, 0x7EA)):
        survey._module(state, req, resp)
    return state


def run(state, tmp_path, keep_going=lambda: True):
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state))
    folder = tmp_path / f"d{len(list(tmp_path.glob('d*')))}"
    folder.mkdir()
    car = Trax()
    elm = Elm327(car)
    elm.connect()
    reason = survey.Survey(elm, path, folder, keep_going=keep_going).run(lambda ctx: True, session=True)
    return json.loads(path.read_text()), reason, car


def full_blocks(asked):
    """(module, block) in the order in which each block was read to its end."""
    return [(req, item >> 8) for req, item in dict.fromkeys(asked) if item & 0xFF == 0xFF]


def test_likely_blocks_of_every_module_come_first_and_nothing_is_left_out(tmp_path, trax):
    state, reason, car = run(start(tmp_path), tmp_path)
    assert reason == "mapping finished"
    likely = [(0x7E0, 2), (0x7E2, 1), (0x241, 0), (0x241, 1), (0x241, 2)]
    blocks = full_blocks(car.asked)
    assert blocks[:5] == likely
    assert sorted(blocks) == sorted((req, hh) for req in ITEMS for hh in range(6))
    for req, items in ITEMS.items():
        got = {int(k[3:], 16) for k in state["modules"][f"{req:03X}"]["items"] if k.startswith("22:")}
        assert got == items


def test_several_items_at_once_waits_for_the_engines_items(tmp_path, trax):
    state, _, _ = run(start(tmp_path), tmp_path)
    assert survey.TOO_FEW not in state["places"]["together"]["result"]


def test_a_survey_that_tried_it_too_early_tries_again(tmp_path):
    path = tmp_path / "s.json"
    state = {**survey.new_state(), "stage": "map", "bus": {"heard_s": 1},
             "places": {"together": {"result": f"stopped: {survey.TOO_FEW}"}, "long": {"result": "x"}}}
    path.write_text(json.dumps(state))
    assert set(survey.load_state(path)["places"]) == {"long"}


def test_the_trax_half_way_through_its_first_module_goes_to_the_engine_next(tmp_path, trax):
    """The Trax's survey as it stood on 12/30: 241 was in its empty blocks, and the rest had not begun."""
    state = start(tmp_path)
    body = state["modules"]["241"]
    body["done"].update({"ident": True, "1A": True, "21": True})
    body["b22"] = {"probe": 256, "live": [0, 2, 1, 3, 4, 5], "found": 2, "answers": True, "silent": []}
    body["next"]["22"] = 256 * 4  # blocks 0, 2, 1 and 3 read
    assert survey.map_order(state) == ["7E0", "7E2", "241"]
    state, reason, car = run(state, tmp_path)
    assert reason == "mapping finished"
    assert full_blocks(car.asked)[:2] == [(0x7E0, 2), (0x7E2, 1)]
    assert [b for b in full_blocks(car.asked) if b[0] == 0x241] == [(0x241, 4), (0x241, 5)]  # carried on


def test_the_block_test_finds_the_trax_blocks_that_looked_empty():
    lows = {0x40: {5, 6, 7, 8}, 0x81: {8, 9, 0x34}, 0x82: {4, 5, 6}, 0x84: {0x34, 0x36, 0x37, 0x38}}
    assert all(low & set(survey.BLOCK_PROBES) for low in lows.values())
    assert survey.SESSION_PROBES == (0x00, 0x01, 0x02, 0x80)  # the session's place in its list is kept
