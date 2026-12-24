"""all-drives.csv, the repair log, and notes on drives."""

import csv
import hashlib
import io
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from wrangler_obd import drives, logbook, receiver
from wrangler_obd.app import App, serve

from test_drives import drive


def saved(data: Path, name: str, doc: dict | None = None, pi: dict | None = None, minutes: float = 12) -> Path:
    folder = data / name
    folder.mkdir(parents=True)
    rows = ["timestamp,elapsed_s,rpm (rpm),module_voltage (V)"] + [f"x,{t * 10},700,14.1" for t in range(int(minutes * 6) + 1)]
    (folder / "log.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    if doc is not None:
        (folder / "report.json").write_text(json.dumps(doc), encoding="utf-8")
    if pi is not None:
        (folder / "pi-drive.json").write_text(json.dumps(pi), encoding="utf-8")
    return folder


def table(data: Path) -> list[dict]:
    text = (data / logbook.ALL_DRIVES).read_text(encoding="utf-8-sig")
    return list(csv.DictReader(io.StringIO(text, newline="")))


REPORT = {"drive": {"duration_min": 31.5, "miles": 18.2, "mpg_est": 17.4, "mpg_from": "pcm", "idle_ltft_b1": 3.1,
                    "running_avg_v": 14.1, "cranking_min_v": 9.8},
          "cranking": {"cranking_min_v": 9.8, "crank_s": 0.9}, "check_engine_light_on": True,
          "trouble_codes": {"stored": [{"code": "P0456"}, {"code": "P0300"}], "pending": [], "permanent": None},
          "code_checks": {"changes": [{}]}, "owner_notes": ""}


def test_every_recording_gets_a_row_with_what_was_measured(tmp_path):
    saved(tmp_path, "2026-12-14 0801 jeep drive", REPORT, {"end_reason": "key off (truck went quiet)"})
    saved(tmp_path, "2026-12-15 0801 jeep no start", {"key_on_no_start": {"lowest_v": 8.7}, "drive": {"running_avg_v": None}},
          {"end_reason": "key on, no start"}, minutes=0.5)
    saved(tmp_path, "2026-11-16 0800 monitor", {"drive": {"duration_min": 12.0, "mpg_est": 11.0}, "owner_notes": "commute"})
    saved(tmp_path, "2026-11-15 1700 monitor")  # no report: worked out from the log
    saved(tmp_path, "2026-12-16 0900 report")   # not a recording of a drive
    assert logbook.update_all_drives(tmp_path)
    old, mon, jeep, none = table(tmp_path)
    assert (jeep["date"], jeep["time"], jeep["kind"], jeep["minutes"], jeep["miles"]) == ("2026-12-14", "08:01", "drive", "31.5", "18.2")
    assert (jeep["mpg"], jeep["mpg_from"], jeep["crank_s"], jeep["cranking_min_v"]) == ("17.4", "pcm", "0.9", "9.8")
    # Read and empty is not the same as not read.
    assert (jeep["stored_codes"], jeep["pending_codes"], jeep["permanent_codes"]) == ("P0456 P0300", "none", "")
    assert jeep["check_engine_light"] == "on" and jeep["how_it_ended"] == "key off (truck went quiet)" and jeep["code_changes"] == "1"
    assert (none["kind"], none["no_start_lowest_v"], none["how_it_ended"]) == ("no start", "8.7", "key on, no start")
    assert (mon["kind"], mon["mpg"], mon["mpg_from"], mon["notes"]) == ("app recording", "11.0", "estimate", "commute")
    assert old["minutes"] == "12.0" and old["running_avg_v"] == "14.1" and old["check_engine_light"] == ""
    assert [r["folder"] for r in drives.history(tmp_path)] == ["2026-11-15 1700 monitor", "2026-11-16 0800 monitor", "2026-12-14 0801 jeep drive"]


def test_an_unchanged_table_is_not_written_again_and_no_drives_make_no_file(tmp_path):
    assert not logbook.update_all_drives(tmp_path) and not logbook.update_all_drives(tmp_path / "nowhere")
    assert not list(tmp_path.iterdir())
    folder = saved(tmp_path, "2026-12-14 0801 jeep drive", REPORT)
    logbook.update_all_drives(tmp_path)
    os.utime(tmp_path / logbook.ALL_DRIVES, (1, 1))
    logbook.update_all_drives(tmp_path)
    assert (tmp_path / logbook.ALL_DRIVES).stat().st_mtime == 1
    logbook.save_notes(tmp_path, folder.name, "new")
    logbook.update_all_drives(tmp_path)
    assert table(tmp_path)[0]["notes"] == "new"


def test_a_file_that_can_not_be_written_or_is_not_ours_is_left_alone(tmp_path, monkeypatch):
    saved(tmp_path, "2026-12-14 0801 jeep drive", REPORT)
    (tmp_path / logbook.ALL_DRIVES).write_text("my own list\n")
    assert not logbook.update_all_drives(tmp_path)
    assert (tmp_path / logbook.ALL_DRIVES).read_text() == "my own list\n"
    (tmp_path / logbook.ALL_DRIVES).unlink()

    def locked(*a):
        raise PermissionError("open in Excel")
    monkeypatch.setattr(logbook.os, "replace", locked)
    assert not logbook.update_all_drives(tmp_path)
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("text", ["[]", "{", "null", '{"drive": 5}', '{"trouble_codes": "x", "drive": {"running_avg_v": 1}}',
                                  '{"cranking": [1], "drive": {"running_avg_v": 1}}'])
def test_a_damaged_report_costs_only_its_own_numbers(tmp_path, text):
    saved(tmp_path, "2026-12-14 0801 jeep drive", REPORT)
    bad = saved(tmp_path, "2026-12-15 0801 jeep drive")
    (bad / "report.json").write_text(text)
    assert logbook.update_all_drives(tmp_path)
    first, second = table(tmp_path)
    assert first["mpg"] == "17.4" and second["date"] == "2026-12-15"
    drives.history(tmp_path)


def _send(rec, drive_id, epoch, kind=None):
    files = {"log.csv": b"timestamp,elapsed_s,rpm (rpm)\nx,0,700\nx,700,700\n", "report.json": json.dumps(REPORT).encode()}
    digests = {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}
    for n, b in files.items():
        rec.put_file(drive_id, n, b, digests[n])
    return rec.finish(drive_id, {"files": digests, "start_epoch": epoch, "end_reason": "key off (power went off)"})


def test_a_drive_from_the_pi_joins_the_table_of_its_own_car(tmp_path):
    saved(tmp_path / "jeep-data", "2026-11-16 0800 monitor", {"drive": {"duration_min": 12.0}})  # there already
    now = time.time()
    for car in ("jeep", "trax"):
        rec = receiver.Receiver(tmp_path / f"{car}-data", "t" * 32, label=f"{car} drive")
        rec.data_dir.mkdir(exist_ok=True)
        _send(rec, "20261224-080000-abcd", now)
    deadline = time.time() + 5
    while time.time() < deadline and not all((tmp_path / f"{c}-data" / logbook.ALL_DRIVES).exists() for c in ("jeep", "trax")):
        time.sleep(0.02)
    jeep, trax = table(tmp_path / "jeep-data"), table(tmp_path / "trax-data")
    assert len(jeep) == 2 and jeep[1]["how_it_ended"] == "key off (power went off)"
    assert len(trax) == 1 and "trax drive" in trax[0]["folder"]


# -- notes ----------------------------------------------------------------------------------------


def test_notes_go_into_a_file_of_their_own(tmp_path):
    folder = saved(tmp_path, "2026-12-14 0801 jeep drive", REPORT)
    before = (folder / "report.json").read_bytes()
    assert logbook.save_notes(tmp_path, folder.name, "  =smelled hot, 40 °F\nwindy  ") == "=smelled hot, 40 °F\nwindy"
    assert (folder / "drive-notes.txt").read_text(encoding="utf-8") == "=smelled hot, 40 °F\nwindy\n"
    assert (folder / "report.json").read_bytes() == before
    logbook.update_all_drives(tmp_path)
    assert table(tmp_path)[0]["notes"] == "'=smelled hot, 40 °F windy"  # one line, and no formula
    assert receiver.received_drives(tmp_path)[0]["drive_notes"].endswith("windy")
    logbook.save_notes(tmp_path, folder.name, "")
    assert logbook.read_notes(folder) == ""


@pytest.mark.parametrize("name", ["", None, "..", ".incoming", "../2026-12-14 0801 jeep drive", "2026-12-14 0801 jeep drive/..",
                                  "nothing", "2026-12-20 0801 jeep drive", 5, ["x"]])
def test_notes_only_go_into_a_drives_folder(tmp_path, name):
    saved(tmp_path / "data", "2026-12-14 0801 jeep drive")
    (tmp_path / "data" / ".incoming").mkdir()
    with pytest.raises(ValueError):
        logbook.save_notes(tmp_path / "data", name, "x")


# -- repairs ----------------------------------------------------------------------------------------


def test_a_repair_is_added_and_read_back(tmp_path):
    data = tmp_path / "jeep-data"
    logbook.add_repair(data, "2026-12-24", "123,456 mi", " new alternator,\n\"135 A\" ")
    logbook.add_repair(data, "", None, "+12 V wire replaced")
    one, two = logbook.repairs(data)
    assert (one["date"], one["odometer_mi"], one["work_done"]) == ("2026-12-24", "123456", 'new alternator, "135 A"')
    assert two["work_done"] == "+12 V wire replaced" and two["odometer_mi"] == "" and len(two["date"]) == 10
    raw = (data / "repair-log.csv").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbfdate,odometer_mi,work_done,entered_at\r\n") and raw.count(b"\r\n") == 3


@pytest.mark.parametrize("when, miles, work, says", [
    ("12/24/2026", "", "x", "date"), ("2026-13-01", "", "x", "date"), ("", "about 100k", "x", "odometer"),
    ("", "-5", "x", "odometer"), ("", "", "  ", "what was done"),
])
def test_what_makes_no_sense_is_refused(tmp_path, when, miles, work, says):
    with pytest.raises(ValueError, match=says):
        logbook.add_repair(tmp_path, when, miles, work)
    assert not (tmp_path / "repair-log.csv").exists()


@pytest.mark.parametrize("text, count", [
    ("date,odometer_mi,work_done,entered_at\n12/1/2026,1,brakes,", 1),            # Excel's dates, no line end
    ("\ufeffwork_done;date\r\nbrakes;1.12.2026\r\n", 1),                          # other order, semicolons
    ("date,work_done,cost\n2026-12-01,brakes,$80\n,,\n", 1),                       # a column of the owner's own
    ("date,odometer_mi,work_done,entered_at\n2026-12-01,1,\"two\nlines\",x\n", 1),
])
def test_a_log_the_owner_edited_keeps_every_line(tmp_path, text, count):
    path = tmp_path / "repair-log.csv"
    path.write_bytes(text.encode())
    logbook.add_repair(tmp_path, "2026-12-24", "9", "oil; filter, 6 qt")
    assert path.read_bytes().startswith(text.encode())
    rows = logbook.repairs(tmp_path)
    assert len(rows) == count + 1 and rows[-1]["work_done"] == "oil; filter, 6 qt" and rows[-1]["date"] == "2026-12-24"
    assert rows[0]["work_done"]


def test_a_log_with_other_columns_or_open_elsewhere_is_not_touched(tmp_path, monkeypatch):
    path = tmp_path / "repair-log.csv"
    path.write_text("something,else\n1,2\n")
    with pytest.raises(ValueError, match="work_done"):
        logbook.add_repair(tmp_path, "", "", "x")
    assert path.read_text() == "something,else\n1,2\n"
    path.unlink()
    real = open

    def locked(file, mode="r", *a, **k):
        if "a" in mode:
            raise PermissionError("in use")
        return real(file, mode, *a, **k)
    monkeypatch.setattr("builtins.open", locked)
    with pytest.raises(ValueError, match="open in another program"):
        logbook.add_repair(tmp_path, "", "", "x")


def get(base, path):
    with urllib.request.urlopen(base + path) as r:
        return json.loads(r.read())


def post(base, path, body):
    request = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def test_the_pages_requests(tmp_path):
    data = tmp_path / "jeep-data"
    folder = saved(data, "2026-12-14 0801 jeep drive", REPORT)
    server = serve(App(data), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        (row,) = get(base, "/api/history")
        assert row["drive_notes"] == "" and (data / "all-drives.csv").exists()
        assert post(base, "/api/notes", {"folder": folder.name, "notes": "wet road"}) == {"notes": "wet road"}
        assert get(base, "/api/history")[0]["drive_notes"] == "wet road"
        post(base, "/api/repairs", {"date": "2026-12-24", "odometer": "", "work": "battery clamp"})
        assert get(base, "/api/repairs")[0]["work_done"] == "battery clamp"
        assert "error" in post(base, "/api/notes", {"folder": "../x", "notes": "y"})
        assert "error" in post(base, "/api/repairs", {})
    finally:
        server.shutdown()
        server.server_close()


def test_a_whole_simulated_drive_ends_up_in_the_table(tmp_path):
    folder = tmp_path / "2026-12-14 0801 jeep drive"
    folder.mkdir()
    (folder / "log.csv").write_text("timestamp,elapsed_s,rpm (rpm)\nx,0,700\n", encoding="utf-8")
    (folder / "report.json").write_text(json.dumps({"drive": drives.drive_summary(drive())}), encoding="utf-8")
    logbook.update_all_drives(tmp_path)
    (row,) = table(tmp_path)
    assert row["mpg_from"] == "estimate" and float(row["miles"]) > 5 and row["warmup_min"] == "6.7"
    assert set(row) == set(logbook.COLUMNS)
