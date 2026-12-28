import pytest


@pytest.fixture(autouse=True)
def _no_real_ssh_key(monkeypatch):
    """Installer tests must never make or read a login key in the real home folder."""
    from wrangler_obd import pisetup

    monkeypatch.setattr(pisetup, "pc_public_key", lambda echo=print, home=None: "")


@pytest.fixture(autouse=True)
def _jeep_profile():
    """Every test starts, and ends, on the default (Jeep) vehicle profile."""
    from wrangler_obd import vehicles

    vehicles.use(None)
    yield
    vehicles.use(None)


@pytest.fixture(autouse=True)
def _saved_documents_fit_their_definition(monkeypatch):
    """Every report.json and pi-drive.json any test writes has only fields that report_fields.py defines.

    Collected and checked at the end: an exception inside the recorder's thread would be swallowed."""
    from wrangler_obd import carlogger, report, report_fields, sync

    found = []
    to_json, finish = report.to_json, carlogger.DriveStore.finish

    def checked_json(doc):
        found.extend(report_fields.problems(doc))
        return to_json(doc)

    def checked_finish(self, partial, meta):
        if meta.get("kind") in (None, sync.NO_START):
            found.extend(report_fields.problems(meta, report_fields.PiDrive))
        return finish(self, partial, meta)

    monkeypatch.setattr(report, "to_json", checked_json)
    monkeypatch.setattr(carlogger.DriveStore, "finish", checked_finish)
    yield
    assert not found, "fields to define in src/wrangler_obd/report_fields.py:\n" + "\n".join(sorted(set(found)))
