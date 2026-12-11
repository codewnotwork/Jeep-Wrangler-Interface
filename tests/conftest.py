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
