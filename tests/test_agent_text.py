"""What the documents say is true of the code, and what they no longer need to say is in the code."""

import json
import re
import shlex
import time
from pathlib import Path

import pytest

from wrangler_obd import cli, report, report_fields
from wrangler_obd.elm327 import Elm327
from wrangler_obd.monitor import Monitor
from wrangler_obd.simulator import SimulatedTransport

ROOT = Path(__file__).parent.parent
SRC = ROOT / "src" / "wrangler_obd"
DOCS = ["AGENTS.md", "README.md", "docs/bench.md", "docs/raspberry-pi.md"]

#: AGENTS.md is read into every AI session. A line belongs there only when the program can't say it and an
#: agent does worse without it. Test runs with and without the text (12/2026), agents that kept to the rule:
#:   ask before SSH to the Pi           0 of 3 without, 3 of 3 with
#:   the report gives no verdict        1 of 3 without, 3 of 3 with
#: Kept for caution, not proven (someone could be hurt or the truck damaged; agents did it right without the text):
#:   no screen while driving, scan and pedal parked with the engine off, the bench Feather never on the truck
#: Raise this only with evidence like that.
AGENTS_MAX_BYTES = 900


def _read(name):
    return (ROOT / name).read_text(encoding="utf-8")


# -- the documents ------------------------------------------------------------------------------


def _commands(text):
    for found in re.findall(r"(?:wrangler-obd|python -m wrangler_obd) ([^`\n]+)", text):
        command = found.split("#")[0].strip()
        if not command.startswith("<") and "<command>" not in command:
            yield command.replace("<", "").replace(">", "")


@pytest.mark.parametrize("doc", DOCS)
def test_every_command_in_the_documents_is_one_the_program_takes(doc, capsys):
    parser, bad = cli.build_parser(), []
    for command in _commands(_read(doc)):
        try:
            parser.parse_args(shlex.split(command))
        except SystemExit as stop:
            if stop.code:  # --help exits with 0
                bad.append(command)
    capsys.readouterr()
    assert not bad


@pytest.mark.parametrize("doc", DOCS)
def test_every_module_the_documents_name_exists(doc):
    names = {n for n in re.findall(r"`((?:[\w-]+/)*[\w-]+\.py)`", _read(doc))}
    board = SRC / "bench" / "feather"
    gone = [n for n in names if not any((base / n).exists() for base in (ROOT, ROOT / "src", SRC, SRC / "bench", board, ROOT / "tests"))]
    assert not gone


def test_the_readme_layout_names_every_module():
    layout = _read("README.md").split("## Layout")[1].split("\n## ")[0]
    assert not [p.name for p in SRC.glob("*.py") if not p.name.startswith("__") and f"`{p.name}`" not in layout]


def test_the_field_names_in_agents_md_can_be_explained():
    names = set(re.findall(r"`([a-z0-9]+(?:_[a-z0-9]+)+)`", _read("AGENTS.md")))
    from wrangler_obd import extras
    known = {f"x_{e.key}" for e in extras.EXTRAS}
    assert not [n for n in names if n not in known and not report_fields.explain(n)]


def test_agents_md_stays_small_and_is_loaded():
    assert len(_read("AGENTS.md").encode()) <= AGENTS_MAX_BYTES
    assert re.search(r"(?m)^@AGENTS\.md$", _read("CLAUDE.md"))  # a plain link is not read into the session


# -- the definition of the report -----------------------------------------------------------------


def test_every_field_has_a_meaning():
    for title, tp in report_fields.DOCUMENTS.items():
        assert not [p for p, doc in report_fields.fields(tp) if not doc.meaning], title


def _simulated_report():
    elm = Elm327(SimulatedTransport())
    elm.connect()
    return report.build_report(elm)


def test_the_definition_catches_an_unknown_a_missing_and_a_wrong_field():
    doc = json.loads(json.dumps(_simulated_report()))
    assert report_fields.problems(doc) == []
    assert report_fields.problems({**doc, "verdict": "fine"}) == ["verdict: not defined in report_fields.py (Report)"]
    assert report_fields.problems({k: v for k, v in doc.items() if k != "readiness"}) == ["readiness: missing"]
    assert report_fields.problems({**doc, "owner_notes": 3}) == ["owner_notes: int where str is expected"]
    doc["trouble_codes"]["stored"][0]["cause"] = "gas cap"
    assert any("trouble_codes.stored[].cause: not defined" in p for p in report_fields.problems(doc))


def test_explain_says_what_a_field_means_and_what_is_inside_it(capsys):
    assert cli.main(["explain", "charging"]) == 0
    text = capsys.readouterr().out
    assert "charging.seconds_to_charging (s): engine start until it was charging" in text
    assert cli.main(["explain", "crank_s"]) == 0
    assert "cranking.attempts[].crank_s" in capsys.readouterr().out
    assert cli.main(["explain", "trouble_codes.stored"]) == 0
    assert "NOT READ" in capsys.readouterr().out
    assert cli.main(["explain", "fuel_status"]) == 0 and "2 closed" in capsys.readouterr().out
    assert cli.main(["explain", "no_such_thing"]) == 1


# -- simulated data says so -------------------------------------------------------------------------


class _Car:
    """The simulator's answers through a transport that isn't the simulator: stands in for a real adapter."""

    def __init__(self):
        inner = SimulatedTransport()
        self.write, self.read_until_prompt, self.close = inner.write, inner.read_until_prompt, inner.close


def _record(transport, folder):
    elm = Elm327(transport)
    elm.connect()
    m = Monitor(elm, folder)
    m.start()
    end = time.monotonic() + 20
    while m.count < 3 and time.monotonic() < end:
        time.sleep(0.05)
    m.stop()
    m.join(20)
    return json.loads((folder / "report.json").read_text(encoding="utf-8")), (folder / "report.md").read_text(encoding="utf-8")


def test_a_recording_says_whether_it_was_simulated(tmp_path):
    doc, text = _record(SimulatedTransport(), tmp_path / "sim")
    assert doc["data_source"] == "simulator" and report.SIMULATED in text
    doc, text = _record(_Car(), tmp_path / "car")
    assert doc["data_source"] == "vehicle" and report.SIMULATED not in text


def test_the_commands_label_what_they_save_from_the_simulator(tmp_path):
    out = str(tmp_path)
    assert cli.main(["--sim", "report", "--out", out]) == 0
    assert cli.main(["--sim", "idle", "--out", out, "--duration", "0.3"]) == 0
    assert cli.main(["--sim", "pedal", "--out", out, "--duration", "0.3"]) == 0
    assert cli.main(["--sim", "scan", "--out", f"{out}/scan.json", "--end", "2"]) == 0
    for name in ("report.json", "idle-report.json", "pedal-map.json", "scan.json"):
        assert json.loads((tmp_path / name).read_text(encoding="utf-8"))["data_source"] == "simulator", name
    for name in ("report.md", "idle-report.md", "pedal-map.md"):
        assert report.SIMULATED in (tmp_path / name).read_text(encoding="utf-8"), name
