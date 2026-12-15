"""The PC side of the hidden-item watch (decoder.py): pairing answers with readings, and naming them."""

import csv
import json
import math
import random
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from wrangler_obd import cli, decoder
from wrangler_obd.app import App, serve

#: Engine rpm per mph in 1st to overdrive (42RLE, 3.73 axle, 32.1 in tires).
RPM_PER_MPH = [114.0, 63.0, 40.0, 28.0]


def gear_for(mph):
    return 1 if mph < 15 else 2 if mph < 28 else 3 if mph < 40 else 4


def make_drives(root, n_drives=3, passes=600, first_day=10, seed=1):
    """Drives as the Pi writes them (log.csv and items.csv), with hidden items whose meaning is known."""
    rng = random.Random(seed)
    root = Path(root)
    counter, learned = 1000, [0x41, 0x43, 0x42]
    keys = ["7E0 22:B012", "7E0 22:B013", "7E0 22:B015", "7E0 22:B020", "7E0 21:30", "7E0 22:0150", "7E0 22:9E10",
            "7E0 22:9E20", "7E0 22:2A00", "7E0 22:0300", "7E0 22:0310", "7E0 22:0400", "784 21:01"]
    k = 0
    for d in range(n_drives):
        folder = root / f"2026-12-{first_day + d:02d} 0800 jeep drive"
        folder.mkdir(parents=True)
        coolant = 10.0 + 5 * d
        with open(folder / "log.csv", "w", newline="", encoding="utf-8") as lf, \
                open(folder / "items.csv", "w", newline="", encoding="utf-8") as itf:
            log, items = csv.writer(lf), csv.writer(itf)
            log.writerow(["timestamp", "elapsed_s", "rpm (rpm)", "speed (km/h)", "coolant_temp (°C)", "throttle (%)",
                          "engine_load (%)", "fuel_level (%)"])
            items.writerow(["elapsed_s", "module", "item", "raw"])
            for i in range(passes):
                t = i * 0.8
                phase = math.sin(t / 40.0)
                mph = max(0.0, 35 + 30 * phase + rng.uniform(-2, 2)) if t > 30 else 0.0
                gear = gear_for(mph)
                rpm = 700 + rng.uniform(-10, 10) if mph < 3 else mph * RPM_PER_MPH[gear - 1] + rng.uniform(-15, 15)
                kmh = round(mph * 1.609344)
                coolant = min(95.0, coolant + 0.08)
                throttle = 14 if mph < 3 else 14 + 40 * max(0.0, phase) + rng.uniform(0, 5)
                if i % 10 == 0 and i:
                    counter += 1
                stamp = f"{t:.3f}"
                log.writerow(["2026-12-10T08:00:00.000+00:00", stamp, f"{rpm:.3f}", f"{kmh:.3f}", f"{coolant:.3f}",
                              f"{throttle:.3f}", f"{20 + throttle:.3f}", "61.000" if i % 10 == 0 else ""])
                values = {
                    "7E0 22:B012": int(rpm * 4).to_bytes(2, "big"),                       # rpm x 4
                    "7E0 22:B013": round(mph * 128).to_bytes(2, "big"),                   # mph x 128
                    "7E0 22:B015": bytes([gear]),                                         # the gear
                    "7E0 22:B020": round((coolant * 1.8 + 32) * 64).to_bytes(2, "big"),   # °F x 64
                    "7E0 21:30": bytes([0x00, 0x11, int(coolant) + 40, 0x22]),             # byte C: °C + 40
                    "7E0 22:0150": counter.to_bytes(2, "big"),                            # counts up
                    "7E0 22:9E10": bytes([learned[d % len(learned)]]),                    # learned: one per drive
                    "7E0 22:9E20": bytes([0x12, 0x34]),                                   # never changes
                    "7E0 22:2A00": b"1J4AA5D1",                                           # text
                    "7E0 22:0300": bytes([0x40 | (throttle < 15)]),                       # closed throttle, on/off
                    "7E0 22:0310": bytes([rng.randrange(8) << 4 | (throttle > 40) << 1]),  # one flag bit in noise
                    "7E0 22:0400": bytes([rng.randrange(256)]),                           # noise
                    "784 21:01": round(kmh * 64).to_bytes(2, "big"),                      # ABS: km/h x 64
                }
                for _ in range(3):  # three items a pass, like the Pi
                    key = keys[k % len(keys)]
                    k += 1
                    module, item = key.split(" ")
                    items.writerow([stamp, module, item, values[key].hex().upper()])
    return root


def test_each_kind_of_item_is_recognised(tmp_path):
    make_drives(tmp_path)
    doc = decoder.analyse(tmp_path)
    assert len(doc["drives"]) == 3 and doc["reads"] == 3 * 600 * 3 and doc["reads_without_a_log_row"] == 0
    found = {r["item"]: r for r in doc["items"]}
    assert {k: r["class"] for k, r in found.items()} == {
        "7E0 22:B012": "match", "7E0 22:B013": "match", "7E0 22:B020": "match", "7E0 21:30": "match",
        "784 21:01": "match", "7E0 22:B015": "state", "7E0 22:0300": "state", "7E0 22:0150": "counter",
        "7E0 22:9E10": "learned", "7E0 22:0310": "flags", "7E0 22:0400": "unexplained", "7E0 22:2A00": "text",
        "7E0 22:9E20": "still",
    }
    assert doc["counts"] == {"match": 5, "state": 2, "counter": 1, "learned": 1, "flags": 1, "possible": 0,
                             "unexplained": 1, "text": 1, "still": 1}

    def read(key):
        b = found[key]["best"]
        return b["signal"], b["unit"], b["formula"]

    assert read("7E0 22:B012") == ("rpm", "rpm", "AB / 4")
    assert read("7E0 22:B013") == ("speed", "mph", "AB / 128")          # the truck keeps mph, OBD says km/h
    assert read("7E0 22:B020") == ("coolant_temp", "°F", "AB / 64")
    assert read("7E0 21:30") == ("coolant_temp", "°C", "C − 40")
    assert read("784 21:01") == ("speed", "km/h", "AB / 64")
    assert found["7E0 22:B012"]["best"]["r"] > 0.99 and found["7E0 22:B012"]["drives"] == 3

    gear = found["7E0 22:B015"]["state"]
    assert gear["signal"] == decoder.GEARING and gear["strength"] > 0.95
    assert [g["value"] for g in gear["groups"]] == [1, 2, 3, 4]
    assert [g["mean"] for g in gear["groups"]] == pytest.approx(RPM_PER_MPH, rel=0.05)
    closed = found["7E0 22:0300"]["state"]
    assert closed["measure"] == "split" and closed["strength"] == 1.0
    assert found["7E0 22:0150"]["counter"]["part"] == "AB"
    assert [x["raw"] for x in found["7E0 22:9E10"]["learned"]] == ["41", "43", "42"]
    flag = found["7E0 22:0310"]["flags"][0]
    assert (flag["part"], flag["bit"], flag["strength"]) == ("A", 1, 1.0) and flag["signal"] in ("throttle", "engine_load")
    assert found["7E0 22:2A00"]["text"] == "1J4AA5D1"
    # Strongest findings first, by kind.
    assert [r["class"] for r in doc["items"]] == sorted((r["class"] for r in doc["items"]), key=decoder.CLASS_ORDER.index)


@pytest.mark.parametrize("part, a, b, unit, spread, expected", [
    ("AB", 0.25, 0.1, "rpm", 3000, ("AB / 4", "rpm")),
    ("AB", 0.25, 1.2, "rpm", 1800, ("AB / 4", "rpm")),  # a little noise in the offset is no offset
    ("A", 1.0, -48.3, "°C", 100, ("A − 50", "°C")),     # the roundest number close enough
    ("AB", 1 / 64 / 1.8, -32 / 1.8, "°C", 80, ("AB / 64", "°F")),
    ("C", 1.0, -39.6, "°C", 80, ("C − 40", "°C")),
    ("AB", 1.609344 / 128, 0.0, "km/h", 100, ("AB / 128", "mph")),
    ("A", 100 / 255, 0.0, "%", 100, ("A × 100 / 255", "%")),
    ("A", -0.5, 100.0, "%", 100, ("−A / 2 + 100", "%")),
    ("AB", 0.0123, 7.77, "%", 100, ("AB × 0.0123 + 8", "%")),  # no round scale: not tidy
])
def test_formula_shows_the_tidiest_way_to_read_an_item(part, a, b, unit, spread, expected):
    got = decoder.formula(part, a, b, unit, spread)
    assert (got["formula"], got["unit"]) == expected
    assert got["tidy"] == ("×" not in expected[0] or "/" in expected[0])


def test_report_is_saved_and_redone_when_new_drives_arrive(tmp_path):
    (tmp_path / "2026-12-01 0800 jeep drive").mkdir()  # an older drive, before the watch: no items.csv
    (tmp_path / "2026-12-01 0800 jeep drive" / "log.csv").write_text("timestamp,elapsed_s\n", encoding="utf-8")
    assert not decoder.stale(tmp_path) and decoder.summary(decoder.load(tmp_path)) is None
    make_drives(tmp_path, n_drives=2, passes=200)
    with open(tmp_path / "2026-12-11 0800 jeep drive" / "items.csv", "a", newline="", encoding="utf-8") as fh:
        fh.write("9999.000,7E0,22:B012,0BB8\n")  # an answer whose pass never reached log.csv
    catalog = {"modules": {"7E0": {"items": {"22:B012": "", "22:B013": "", "21:30": "", "1A:87": ""}},
                           "784": {"items": {"21:01": ""}}}}
    (tmp_path / "2026-12-09 0800 jeep drive").mkdir()  # a survey drive
    (tmp_path / "2026-12-09 0800 jeep drive" / "survey-catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    assert decoder.stale(tmp_path)

    doc = decoder.run(tmp_path)
    assert doc["drives"] == ["2026-12-10 0800 jeep drive", "2026-12-11 0800 jeep drive"]
    assert doc["reads_without_a_log_row"] == 1 and doc["survey_items"] == 4
    assert not decoder.stale(tmp_path) and decoder.load(tmp_path)["counts"] == doc["counts"]
    md = (tmp_path / "decoder" / "decoder-report.md").read_text(encoding="utf-8")
    assert md.startswith("# Hidden engine data") and "From 2 drives (2026-12-10 0800 jeep drive to" in md
    assert "of the 4 the survey found" in md and "| `7E0 22:B012` | Engine RPM | rpm = AB / 4 |" in md
    for title in ("## Straight-line fit with a reading", "## Few values that split a reading", "## Only counts up",
                  "## Steady within a drive", "## Single bits that split a reading", "## Text"):
        assert title in md

    short = decoder.summary(doc, top=1)
    assert short["counts"] == doc["counts"] and all(len(v) <= 1 for v in short["top"].values())
    assert short["top"]["match"][0]["best"]["r"] >= short["top"]["match"][0]["best"]["r"]

    make_drives(tmp_path, n_drives=1, passes=50, first_day=12, seed=2)
    assert decoder.stale(tmp_path)
    assert decoder.drives_with_items(tmp_path, max_drives=2)[0].name == "2026-12-11 0800 jeep drive"


def test_one_drive_report_reads_in_the_singular(tmp_path):
    make_drives(tmp_path, n_drives=1, passes=200)
    md = decoder.to_markdown(decoder.analyse(tmp_path))
    assert "From 1 drive (2026-12-10 0800 jeep drive), 600 answers." in md
    assert "Only counts up: 0." in md  # a counter needs two drives to be sure


def test_damaged_files_are_skipped(tmp_path):
    make_drives(tmp_path, n_drives=2, passes=100)
    (tmp_path / "2026-12-10 0800 jeep drive" / "items.csv").write_text("not,the,right,header\n1,2,3,4\n",
                                                                     encoding="utf-8")
    with open(tmp_path / "2026-12-11 0800 jeep drive" / "items.csv", "a", encoding="utf-8") as fh:
        fh.write("1.600,7E0,22:B012,NOTHEX\n1.600,7E0,22:B012,\n")
    doc = decoder.analyse(tmp_path)
    assert doc["reads"] == 100 * 3 and len(doc["drives"]) == 2


def test_decode_command_writes_the_report(tmp_path, capsys):
    make_drives(tmp_path, n_drives=2, passes=150)
    assert cli.main(["decode", "--data-dir", str(tmp_path)]) == 0
    assert "Looked at 13 items in 2 drives" in capsys.readouterr().out
    assert (tmp_path / "decoder" / "decoder-report.md").exists()


def test_app_runs_the_decoder_and_shows_the_report(tmp_path):
    data = tmp_path / "jeep-data"
    app = App(data)
    assert app.decoder_state() == {"running": False, "error": None, "stale": False, "drives_with_items": 0,
                                   "report": None}
    make_drives(data, n_drives=2, passes=300)
    assert app.decoder_state()["stale"] and app.decoder_state()["drives_with_items"] == 2

    server = serve(app, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        req = urllib.request.Request(base + "/api/decoder/run", b"{}", {"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            assert r.status == 200
        end = time.time() + 20
        while app.decoding and time.time() < end:
            time.sleep(0.05)
        with urllib.request.urlopen(base + "/api/decoder") as r:
            state = json.loads(r.read())
        assert state["running"] is False and state["error"] is None and state["stale"] is False
        assert state["report"]["counts"]["match"] == 5 and state["report"]["top"]["match"][0]["class"] == "match"
        with urllib.request.urlopen(base + "/view?f=" + urllib.request.quote("decoder/decoder-report.md")) as r:
            assert b"Hidden engine data" in r.read()
    finally:
        server.shutdown()
