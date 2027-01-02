"""The survey must not run on a car whose port carries its internal network: on 12/30 the Trax's check engine
light came on, and its code memory was erased, while the survey sent its test messages."""

import pytest

from wrangler_obd import vehicles
from wrangler_obd.receiver import request_survey
from test_carlogger import logger_for


@pytest.fixture
def car():
    before = vehicles.current().key
    yield vehicles.use
    vehicles.use(before)


def test_the_trax_is_never_surveyed(tmp_path, car):
    logger, _ = logger_for(tmp_path)
    car("trax")
    assert not logger.arm_survey() and not logger._survey_armed().exists()
    logger.apply_requests({"survey": "arm"})
    assert not logger._survey_armed().exists() and not logger._survey_wanted()
    logger.cfg["survey"] = True  # the older setting that surveys on every drive
    assert not logger._survey_wanted()


def test_a_survey_set_before_the_block_is_dropped(tmp_path, car):
    logger, _ = logger_for(tmp_path)
    car("trax")
    armed = logger._survey_armed()
    armed.parent.mkdir(parents=True, exist_ok=True)
    armed.write_text("{}")
    assert not logger._survey_wanted() and not armed.exists()


def test_the_jeep_can_still_be_surveyed(tmp_path, car):
    logger, _ = logger_for(tmp_path)
    car("jeep")
    assert logger.arm_survey() and logger._survey_wanted()


def test_the_apps_button_is_refused_on_the_trax(tmp_path, car):
    car("trax")
    with pytest.raises(RuntimeError, match="blocked on the Trax"):
        request_survey(tmp_path, arm=True)
    request_survey(tmp_path, arm=False)  # taking an old request back still works
