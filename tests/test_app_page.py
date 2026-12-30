"""The app's page: every element its script uses is there, and it only shows what Claude wrote."""

import json
import re
import threading
import urllib.error
import urllib.request
from importlib import resources

import pytest

from wrangler_obd import pisetup
from wrangler_obd.app import App, serve

PAGE = resources.files("wrangler_obd").joinpath("app.html").read_text(encoding="utf-8")


def test_every_element_the_script_names_is_on_the_page():
    ids = re.findall(r'\bid="([\w-]+)"', PAGE)
    assert len(ids) == len(set(ids))
    assert set(re.findall(r'\$\("([\w-]+)"\)', PAGE)) <= set(ids)


def test_the_menu_has_a_page_for_each_button():
    pages = re.findall(r'<button data-page="(\w+)"', PAGE)
    assert pages == ["drives", "trends", "dive", "repairs", "pi", "settings"]
    assert all(f'<section id="page-{p}"' in PAGE for p in pages)


def test_the_page_asks_only_this_computer():
    assert not re.findall(r'(?:src|href)="https?:', PAGE) and "@import" not in PAGE


def test_the_page_is_not_part_of_what_the_pi_runs():
    """So a change to the page alone never makes a Pi update itself."""
    assert not [name for name in pisetup.package_files() if name.endswith(".html")]


def test_the_conclusions_come_from_the_file_in_the_data_folder(tmp_path):
    server = serve(App(tmp_path), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/view?f=deeper-dive.json"
    try:
        with pytest.raises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(url)
        assert missing.value.code == 404  # the page then says there are none yet
        doc = {"written_at": "2026-12-30T13:18:00", "groups": []}
        (tmp_path / "deeper-dive.json").write_text(json.dumps(doc), encoding="utf-8")
        with urllib.request.urlopen(url) as r:
            assert json.loads(r.read()) == doc
    finally:
        server.shutdown()
