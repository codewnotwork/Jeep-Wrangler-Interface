"""The survey asks every address and item there is, and its report counts what it did not ask."""

import json

import pytest

from wrangler_obd import extras, survey
from wrangler_obd.elm327 import Elm327, ElmError
from wrangler_obd.simulator import SimulatedTransport
from test_survey import ParkedVehicle


#: An answer of several frames. The simulator, like the real adapter, gives one frame when asked for one.
LONG = bytes.fromhex("0031701D") + bytes(range(16))


class FullJeep(SimulatedTransport):
    """A truck with an item alone in a block the test items miss, a tire module at 600 that answers on
    504, a 29-bit module, and traffic on the second pair of pins. Everything here is made up."""

    def __init__(self):
        super().__init__(ParkedVehicle())
        self.sent = []
        self.second = False
        self.lose = {"225577"}       # its first answer gets lost
        self.gone_from = None

    def read_for(self, seconds):
        return b"0F1 11 22\r" if self.second else b""

    def _handle(self, cmd):
        self.sent.append((self.protocol, self.header, cmd))
        if cmd.startswith("STP"):
            self.second = True
            return "OK"
        if cmd == "ATZ":
            self.second = False
        if cmd in ("ATCP18",):
            return "OK"
        if self.protocol == "7" and not cmd.startswith("AT"):
            if self.header != 0xDA40F1:
                return "NO DATA"
            if cmd[:6] == "22F190":
                return "18DAF1400462F19041" if self.headers else "62F19041"
            return "61050607" if cmd in ("2105", "21051") else "NO DATA"
        if self.header == 0x600 and not cmd.startswith("AT"):
            return "5040361" + cmd[2:4] + "23" if cmd in ("2120", "2121", "2122", "2123", "2124") and self.headers else "NO DATA"
        if getattr(self, "dead", False) and not cmd.startswith("AT"):
            return "NO DATA"
        if self.header == 0x7E0:
            if self.gone_from and cmd.startswith("22") and cmd[2:6] >= self.gone_from:
                self.dead = True
            if getattr(self, "dead", False):
                return "NO DATA"
            if cmd[:6] in self.lose:
                self.lose.remove(cmd[:6])
                return "NO DATA"
            if cmd[:4] == "2173" and len(cmd) <= 5:
                return self._reply([0x61, 0x73, *LONG])
            if cmd[:6] == "225577" and len(cmd) <= 7:
                return self._reply([0x62, 0x55, 0x77, 0x01, 0x02])
            if cmd.startswith("22") and len(cmd) in (10, 14):
                data = [0x62]
                for i in range(2, len(cmd), 4):
                    data += [*bytes.fromhex(cmd[i:i + 4]), 0x12, 0x34]
                return self._reply(data)
        return super()._handle(cmd)


def jeep_state(**more):
    """As the Pi has it: engine computer mapped by the second version, the sweep nearly done."""
    state = {**survey.new_state(), "schema": "wrangler-survey/2", "stage": "map", "sweep_mode": "all",
             "bus": {"ids": {}}, "sweep_next": survey.SWEEP_LAST + 1}
    del state["places"]
    state["modules"]["7E0"] = {
        "resp": "7E8", "found_by": [], "ident": {}, "dtcs": {}, "refused": {}, "notes": [],
        "items": {"21:73": "0031701D", "22:0200": "0002", "22:9E20": "1234", "22:0234": "0245"},
        "next": {"21": 256, "22": 512}, "done": {"ident": True, "21": True, "22": True},
        "b22": {"probe": 256, "live": [0x02, 0x9E]}}
    return {**state, **more}


def run(tmp_path, transport, state, until=lambda job: job.state["stage"] == "watch"):
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state))
    elm = Elm327(transport)
    elm.connect()
    folder = tmp_path / "d"
    folder.mkdir(exist_ok=True)
    holder = {}
    job = holder["job"] = survey.Survey(elm, path, folder, keep_going=lambda: not until(holder["job"]), listen_s=0.1)
    reason = job.run(lambda ctx: True)
    return json.loads(path.read_text()), folder, reason


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(survey, "RECHECK_GAP_S", 0.0)
    monkeypatch.setattr(survey, "LAST_22", 0x9FFF)


def test_a_finished_jeep_survey_asks_everything_it_passed_over(tmp_path, quick):
    truck = FullJeep()
    state, folder, _ = run(tmp_path, truck, jeep_state())
    engine = state["modules"]["7E0"]
    assert engine["items"]["22:5577"] == "0102"     # alone in its block, and its first answer was lost
    assert engine["items"]["21:73"] == LONG.hex().upper()   # only its first four bytes were kept before
    assert engine["items"]["22:9E20"] == "1234" and all(engine["done"].values())
    asked = {c[2:6] for _, h, c in truck.sent if h == 0x7E0 and c.startswith("22")}
    assert {f"{i:04X}" for i in range(0xA000) if i >> 8 not in (0x02, 0x9E)} <= asked
    # Tire pressures: found at 600, answering on 504, and then mapped like any other module.
    assert "2120 23" in state["recheck"]["600"] and state["modules"]["600"]["resp"] == "504"
    places = state["places"]
    assert places["long"]["found"] == {"18DAF140": ["40 22F190 0462F19041"]}
    assert places["second"]["heard"]["125000"]["frames"] == 1
    assert places["together"]["items_per_request"] == 3
    assert places["standard"]["asked"] == 512
    report = (folder / "report.md").read_text(encoding="utf-8")
    assert "| 7E0 service 22 | 40,960 | 40,960 | 0 |" in report and "7E0 extended session" in report
    # The adapter is back on the truck's own network and address.
    assert truck.protocol == "6" and truck.header == 0x7DF and not truck.second and not truck.headers


def test_nothing_but_reading_is_sent(tmp_path, quick):
    truck = FullJeep()
    run(tmp_path, truck, jeep_state())
    services = {c[:2] for _, _, c in truck.sent if c and not c.startswith(("AT", "ST"))}
    assert services <= {"01", "09", "10", "18", "19", "1A", "21", "22", "23", "3E"}
    sessions = {c[:4] for _, _, c in truck.sent if c.startswith("10")}
    assert sessions <= {"1092", "1081", "1003", "1001"}  # never 1002 or 1085: programming


def test_the_report_counts_what_was_never_asked():
    rows = {r["where"]: r for r in survey.coverage(survey.migrate_v2(jeep_state(sweep_next=0x5D8)))}
    assert rows["Module addresses (11-bit)"]["of"] - rows["Module addresses (11-bit)"]["asked"] == 0x800 - 0x5D8
    engine = rows["7E0 service 22"]
    assert engine["asked"] == 256 * len(survey.BLOCK_PROBES) and engine["note"] == "0 of 256 blocks read in full"
    assert rows["7E0 service 1A"]["asked"] == rows["7E0 service 21"]["asked"] == 0   # cut short before: asked again
    assert rows["29-bit addresses"]["asked"] == 0


def test_a_module_that_goes_quiet_is_not_counted_as_asked(tmp_path, quick):
    truck = FullJeep()
    truck.gone_from = "3010"
    engine = jeep_state()["modules"]["7E0"]
    places = {p: {"result": "done"} for p in survey.OTHER_PLACES}
    state = survey.migrate_v2(jeep_state(modules={"7E0": {**engine, "b22": {"probe": 256, "live": [0x02]}}}))
    state["modules"]["7E0"]["done"].update({"ident": True, "1A": True})
    state["places"], state["recheck"] = places, {f"{a:03X}": "done" for a in survey.RECHECK}
    state, _, reason = run(tmp_path, truck, state)
    assert "stopped answering" in reason
    b = state["modules"]["7E0"]["b22"]
    assert b["live"][state["modules"]["7E0"]["next"]["22"] // 256] == 0x30   # this block is asked again next time


def test_refused_items_are_asked_once_more(tmp_path, quick):
    state = survey.migrate_v2(jeep_state())
    state["modules"]["7E0"]["refused"] = {"22:B010": "22", "22:0777": "22"}
    state["modules"]["7E0"]["done"].update({"ident": True, "21": True, "22": True, "1A": True})
    state["places"], state["recheck"] = ({p: {"result": "done"} for p in survey.OTHER_PLACES},
                                         {f"{a:03X}": "done" for a in survey.RECHECK})
    state, _, _ = run(tmp_path, FullJeep(), state)
    mod = state["modules"]["7E0"]
    assert mod["refused"] == {"22:0777": "22"} and "22:B010" in mod["items"]


def test_answers_that_do_not_repeat_the_question_are_kept():
    assert survey.classify([[0x58, 1, 0xC1, 0x21, 0x60]], "1802FF00") == ("ok", [1, 0xC1, 0x21, 0x60])
    assert survey.classify([[0x59, 2, 0x7B, 1, 2, 3, 9]], "1902FF") == ("ok", [0x7B, 1, 2, 3, 9])
    assert survey.classify([[0x63, 9, 8]], "2301000002") == ("ok", [9, 8])
    assert survey.classify([[0x62, 1, 2, 9]], "220103") == ("none", None)


class Extended(FullJeep):
    """An engine computer that gives more in its extended session, and lets some memory be read."""

    def __init__(self):
        super().__init__()
        self.open = False

    def _handle(self, cmd):
        if self.header == 0x7E0 and self.protocol != "7":
            if cmd[:4] in ("1092", "1081"):
                self.sent.append((self.protocol, self.header, cmd))
                self.open = cmd[:4] == "1092"
                return self._reply([0x50, int(cmd[2:4], 16)])
            if cmd[:4] == "2199":
                return self._reply([0x61, 0x99, 0x42] if self.open else [0x7F, 0x21, 0x31])
            if self.open and cmd[:6] in ("223300", "223377"):
                return self._reply([0x62, *bytes.fromhex(cmd[2:6]), 0x07])
            if self.open and cmd[:6] == "1902FF":  # the 2010 engine computer says "not in this session" without it
                return self._reply([0x59, 0x02, 0x7B])
            if cmd[:10] == "2301000004":
                return self._reply([0x63, 1, 2, 3, 4])
        return super()._handle(cmd)


def test_an_extended_session_and_memory_are_read_and_the_session_is_closed(tmp_path, quick, monkeypatch):
    monkeypatch.setattr(survey, "SESSION_S", 0.1)
    truck = Extended()
    state, folder, _ = run(tmp_path, truck, jeep_state())
    late = state["late"]["7E0"]
    assert late["session"]["answered"]["2199"] == "42" and "21:99" not in state["modules"]["7E0"]["items"]
    assert late["session"]["answered"]["223377"] == "07"   # found because 3300 answered: then all is read
    assert late["session"]["answered"]["1902FF"] == "7B"
    assert late["memory"]["answered"] == {"2301000004": "01020304"}
    assert not truck.open and not survey.late_left(state)
    # Opened anew for each part, and closed each time.
    sent = [c[:4] for _, h, c in truck.sent if h == 0x7E0 and c[:4] in ("1092", "1081")]
    assert len(sent) > 4 and all(a != b for a, b in zip(sent, sent[1:]))
    report = (folder / "report.md").read_text(encoding="utf-8")
    assert "7E0 extended session" in report and "7E0 memory" in report


def test_a_29_bit_module_is_mapped_too(tmp_path, quick):
    truck = FullJeep()
    state, _, _ = run(tmp_path, truck, jeep_state())
    mod = state["modules"]["18DA40F1"]
    assert mod["resp"] == "18DAF140" and mod["items"] == {"21:05": "0607"} and mod["ident"]["22:F190"] == "41"
    assert truck.protocol == "6"
    from wrangler_obd import itemwatch
    assert not [i for i in itemwatch.survey_items(state) if i[0].startswith("18DA")]


class TwoAtOnce(FullJeep):
    """01C as on the Jeep: 504 and 514 both answer the wake-up, and only 514 has items."""

    def _handle(self, cmd):
        if self.header == 0x01C and not cmd.startswith("AT"):
            hears = {0x504, 0x514} if self.cra is None else {self.cra}
            if cmd == "3E01" and self.headers:
                return "\r".join(f"{i:03X}017E" for i in sorted(hears))
            if 0x514 in hears and cmd in ("2107", "21071"):
                return "61070911"
            return "7E01" if cmd == "3E01" else "NO DATA"
        return super()._handle(cmd)


def test_both_modules_behind_one_address_are_asked(tmp_path, quick):
    old = jeep_state()
    old["modules"]["01C"] = {**survey._module(survey.new_state(), 0x01C, 0x504), "notes": []}
    state, folder, _ = run(tmp_path, TwoAtOnce(), old)
    assert state["modules"]["01C"]["resp"] == "504" and not state["modules"]["01C"]["items"]
    assert state["modules"]["01C/514"]["items"] == {"21:07": "0911"}
    assert not survey.again_left(state)   # and every address was asked a second time
    assert "01C/514 service 21 | 256 | 256 | 0 | 1" in (folder / "report.md").read_text(encoding="utf-8")
    from wrangler_obd import itemwatch
    assert ("01C/514", "514", "21:07") in itemwatch.survey_items(state)


@pytest.mark.parametrize("answer, kept", [("BUFFER FULL", True), ("018\r0:617300317", True), ("BUFFER FULL", False)])
def test_an_answer_that_keeps_coming_in_damaged_is_read_slowly_or_reported(tmp_path, quick, answer, kept):
    class Overrun(FullJeep):
        slow = False

        def _handle(self, cmd):
            if cmd.startswith("ATFCSD"):
                self.slow = cmd != "ATFCSD300000"
            if cmd[:4] == "2173" and self.header == 0x7E0 and not (self.slow and kept):
                return answer
            return super()._handle(cmd)

    state, folder, _ = run(tmp_path, Overrun(), jeep_state())
    engine = state["modules"]["7E0"]
    if kept:
        assert engine["items"]["21:73"] == LONG.hex().upper() and not engine["cut"]
    else:
        assert "21:73" in engine["cut"]
        assert "7E0: answers that never came whole" in (folder / "report.md").read_text(encoding="utf-8")


def test_a_busy_module_gets_a_second_and_then_the_usual_wait_is_back():
    class Busy(FullJeep):
        waits, left = [], 2

        def _handle(self, cmd):
            if cmd.startswith("ATST"):
                self.waits.append(cmd)
            if cmd.startswith("225577") and self.left:
                self.left -= 1
                return "7F2278"     # "busy, answer coming", and then nothing in time
            return super()._handle(cmd)

    truck = Busy()
    truck.lose = set()
    elm = Elm327(truck)
    elm.connect()
    with survey.Talker(elm, 0x7E0, 0x7E8) as t:
        assert t.ask("225577") == ("ok", [0x01, 0x02])
        assert truck.waits[-2:] == ["ATSTFF", "ATST32"]


def test_a_module_that_takes_no_service_22_is_left_alone():
    state = jeep_state()
    m = survey._module(state, 0x784, 0x785)
    m["done"] = {"ident": True, "21": True, "22": True}
    m["notes"] = [survey.NO_22]
    assert survey.migrate_v2(state)["modules"]["784"]["done"]["22"] is True


def test_an_adapter_without_a_second_network(tmp_path, quick):
    class Plain(FullJeep):
        def _handle(self, cmd):
            return "?" if cmd.startswith("STP") else super()._handle(cmd)

    state = survey.migrate_v2(jeep_state())
    state["modules"] = {}
    state["recheck"] = {f"{a:03X}": "done" for a in survey.RECHECK}
    state, _, _ = run(tmp_path, Plain(), state)
    assert state["stage"] == "watch" and "second" in state["places"]


def test_a_long_item_is_read_whole_on_a_drive_and_dropped_ones_come_back(tmp_path):
    from wrangler_obd import itemwatch

    (tmp_path / "survey").mkdir()
    (tmp_path / "survey" / "state.json").write_text(json.dumps(jeep_state()))
    (tmp_path / "itemwatch").mkdir()
    (tmp_path / "itemwatch" / "state.json").write_text(json.dumps(
        {"schema": itemwatch.SCHEMA, "drives": 4, "tick": 9, "items": {
            "7E0 21:73": {**itemwatch._entry(), "s": "dropped", "f": 3, "why": "no answer"},
            "7E0 22:0234": {**itemwatch._entry(), "s": "still", "n": 9}}}))
    watch = itemwatch.ItemWatch(tmp_path)
    assert watch.state["items"]["7E0 21:73"]["s"] == "new" and watch.state["items"]["7E0 22:0234"]["s"] == "still"
    truck = FullJeep()
    elm = Elm327(truck)
    elm.connect()
    elm.fast = True
    watch.start(tmp_path)
    for i in range(3):
        watch.read_some(elm, float(i))
    watch.finish()
    assert "7E0,21:73," + LONG.hex().upper() in (tmp_path / "items.csv").read_text()
    asked = [c for _, _, c in truck.sent if c.startswith("2173")]
    assert asked[:2] == ["21731", "2173"] and "21731" not in asked[2:]   # once it is known to be long
    watch.state["items"]["7E0 21:73"]["s"] = "dropped"
    watch.save()
    assert itemwatch.ItemWatch(tmp_path).state["items"]["7E0 21:73"]["s"] == "dropped"   # only one second chance


# -- readings ---------------------------------------------------------------------


def test_engine_oil_temperature_from_the_two_drives():
    oil = next(e for e in extras.EXTRAS if e.key == "oil_temp_0121")
    assert round(oil.decode([0x44]) * 1.8 + 32) == 39 and round(oil.decode([0x98]) * 1.8 + 32) == 190
    assert oil.decode([0xFF]) is None


class LateTransmission(SimulatedTransport):
    """22 B010 gives FF40 (1,023 °F) on its first answers, as the Jeep did at key on 12/29."""

    def __init__(self, bad):
        super().__init__(ParkedVehicle())
        self.bad, self.asked = bad, 0

    def _handle(self, cmd):
        if cmd.startswith("22B010") and self.header == 0x7E0:
            self.asked += 1
            if self.asked <= self.bad:
                return self._reply([0x62, 0xB0, 0x10, 0xFF, 0x40])
        return super()._handle(cmd)


@pytest.mark.parametrize("bad, seen", [(3, True), (10_000, False)])
def test_a_reading_that_starts_impossible_is_asked_again(tmp_path, monkeypatch, bad, seen):
    from wrangler_obd import monitor

    monkeypatch.setattr(monitor, "LATER_TRIES", 5)
    monkeypatch.setattr(extras, "due", lambda entries, count: list(entries))
    truck = LateTransmission(bad)
    elm = Elm327(truck)
    elm.connect()
    mon = monitor.Monitor(elm, tmp_path / "m")
    fast, slow, found = mon._setup()
    assert "trans_temp_b010" in {e.key for e in found}
    got = [mon._read_extras(found) for _ in range(12)]
    assert any("x_trans_temp_b010" in v for v in got) is seen
    if not seen:
        assert truck.asked == 1 + 5   # once at the start, five more, then left alone
