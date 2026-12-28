"""What every field in a saved report means: its type, its unit and how to read it.

This is the one definition of ``report.json`` (``Report``) and of ``pi-drive.json`` (``PiDrive``).
The tests check every report they write against it (``problems``), so a field can't be added, renamed
or change type without its meaning being written here. ``wrangler-obd explain <field>`` prints the
meanings, which is how a person or an AI model reading a report looks one up.

Units are metric unless a field's name or unit says otherwise. No annotations are deferred in this
module (no ``from __future__ import annotations``): the types are read while the program runs.
"""

import types
from collections.abc import Iterator
from typing import (
    Annotated,
    Any,
    Literal,
    NamedTuple,
    TypedDict,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)


class Doc(NamedTuple):
    """The meaning of one field, and its unit ("" when it has none)."""

    meaning: str
    unit: str = ""


# -- parts of report.json ---------------------------------------------------------------------


class Stats(TypedDict, total=False):
    min: Annotated[float, Doc("lowest")]
    mean: Annotated[float, Doc("average")]
    max: Annotated[float, Doc("highest")]
    stdev: Annotated[float, Doc("standard deviation; only for rpm at idle, where it shows how steady the idle is")]


class Gap(TypedDict):
    from_s: Annotated[float, Doc("when the answers stopped", "s")]
    to_s: Annotated[float | None, Doc("when they came back", "s")]


class Named(TypedDict):
    key: Annotated[str, Doc("the reading's column name in log.csv")]
    name: Annotated[str, Doc("the reading's full name")]


class Reading(TypedDict):
    value: Annotated[float, Doc("the value, in this entry's own unit")]
    unit: Annotated[str, Doc("unit of the value")]
    name: Annotated[str, Doc("the reading's full name")]


class VehicleInfo(TypedDict):
    description: Annotated[str, Doc("which car, from the vehicle profile in use")]
    vin: Annotated[str | None, Doc("the VIN the engine computer gave; null: not read")]
    protocol: Annotated[str | None, Doc("how the adapter talks to the car")]
    adapter: Annotated[str | None, Doc("the adapter's own name and version")]
    battery_voltage_at_port: Annotated[float | None, Doc("measured by the adapter at the OBD port", "V")]


class Code(TypedDict):
    code: Annotated[str, Doc("the trouble code")]
    description: Annotated[str, Doc("its standard text")]


class TroubleCodes(TypedDict):
    stored: Annotated[list[Code] | None, Doc("codes that are set. null: NOT READ, which is not 'no codes'. []: read, none")]
    pending: Annotated[list[Code] | None, Doc("seen once, not yet set. null: NOT READ. []: read, none")]
    permanent: Annotated[list[Code] | None, Doc("stay until the PCM itself sees the repair. null: NOT READ. []: read, none")]


class FreezeFrame(TypedDict):
    code: Annotated[str, Doc("the code this was saved for")]
    description: Annotated[str, Doc("its standard text")]
    values: Annotated[dict[str, Reading], Doc("the readings at the moment the code set")]


class MonitorState(TypedDict):
    name: Annotated[str, Doc("the self-test")]
    complete: Annotated[bool, Doc("it has run to the end since the codes were last cleared")]


class Readiness(TypedDict):
    monitors: Annotated[list[MonitorState], Doc("each self-test and whether it has finished; [] with ready null: not read")]
    incomplete: Annotated[list[str], Doc("the ones still to run")]
    ready_for_emissions_test: Annotated[bool | None, Doc("true when none is left to run; null: not read")]


class ManufacturerReading(TypedDict):
    key: Annotated[str, Doc("its column in log.csv is this with x_ in front")]
    name: Annotated[str, Doc("the reading's full name")]
    value: Annotated[float, Doc("the value, in this entry's own unit")]
    unit: Annotated[str, Doc("unit of the value")]
    request: Annotated[str, Doc("module address, then the request that was sent")]
    raw: Annotated[str, Doc("the answer's data bytes, hex")]
    confirmed: Annotated[bool, Doc("false: the meaning or scale has not been checked against something independent")]


class OnboardTest(TypedDict):
    monitor: Annotated[str, Doc("the part being tested")]
    test: Annotated[str, Doc("the test")]
    checks: Annotated[str, Doc("what the test is for, in plain words")]
    result: Annotated[str, Doc("the PCM's own pass or FAIL, with the value and limits")]
    limit_used_pct: Annotated[float | None, Doc("how far the value is toward the limit: 0 is far from it, 100 is at it", "%")]
    mid: Annotated[str, Doc("monitor number, hex")]
    tid: Annotated[str, Doc("test number, hex")]
    value: Annotated[float, Doc("the measured value")]
    min: Annotated[float, Doc("lower limit")]
    max: Annotated[float, Doc("upper limit")]
    unit: Annotated[str, Doc("unit of value, min and max; 'raw' when the unit isn't known")]
    passed: Annotated[bool, Doc("the PCM's own verdict, not this program's")]


class SpeedBand(TypedDict):
    share_of_time_pct: Annotated[float, Doc("share of the drive's time", "%")]
    share_of_fuel_pct: Annotated[float | None, Doc("share of the drive's fuel", "%")]
    miles: Annotated[float, Doc("distance", "miles")]
    mpg: Annotated[float | None, Doc("null when nothing was driven or burned", "mpg")]
    gallons_per_hour: Annotated[float, Doc("fuel rate", "gallons/hour")]


class FuelEconomy(TypedDict, total=False):
    source: Annotated[Literal["pcm", "estimate"], Doc(
        "where the fuel comes from. pcm: the PCM's own fuel mass per injection (22 0255), used with no correction. estimate: "
        "worked out from air flow (older drives, the Trax, `report --duration`). Never compare a pcm mpg with an estimate")]
    method: Annotated[str, Doc("the same in words")]
    is_estimate: Annotated[bool, Doc("true when source is estimate")]
    speed_factor: Annotated[float, Doc("the speed and distance were multiplied by this")]
    seconds: Annotated[float, Doc("time the numbers cover", "s")]
    distance_miles: Annotated[float, Doc("distance", "miles")]
    fuel_gallons: Annotated[float, Doc("fuel", "gallons")]
    mpg: Annotated[float | None, Doc("whole drive", "mpg")]
    l_per_100km: Annotated[float | None, Doc("the same", "L/100 km")]
    average_fuel_gallons_per_hour: Annotated[float, Doc("average fuel rate", "gallons/hour")]
    by_speed: Annotated[dict[str, SpeedBand], Doc("the same numbers by speed band")]
    fuel_cut_s: Annotated[float, Doc("pcm only: time the fuel mass read zero with the engine turning (coasting)", "s")]
    air_flow_estimate_gallons: Annotated[float, Doc("pcm only: the air flow estimate for the same drive, as a check", "gallons")]
    inferred: Annotated[str, Doc("pcm only: what about the number is inferred, not known. A tank of gas is the real check")]


#: "crossings_of_0.45V" is no Python name, so this one is written the other way.
O2Swing = TypedDict("O2Swing", {
    "min": Annotated[float, Doc("lowest", "V")], "max": Annotated[float, Doc("highest", "V")],
    "crossings_of_0.45V": Annotated[int, Doc("times it switched between rich and lean, engine warm")],
})


class SustainedVolts(TypedDict):
    volts: Annotated[float, Doc("highest steady charging voltage, engine running", "V")]
    air_temp_c: Annotated[float | None, Doc("intake air temperature at that time", "°C")]


class Log(TypedDict, total=False):
    file: Annotated[str | None, Doc("the recording")]
    samples: Annotated[int, Doc("rows in it")]
    duration_s: Annotated[float, Doc("its length", "s")]
    overall: Annotated[dict[str, Stats], Doc("every reading over the whole recording")]
    segments: Annotated[dict[str, dict[str, int | Stats]], Doc(
        "idle: warm, settled, foot off the pedal. cruise: warm, 25 mph or more, coasting left out "
        "(fuel cut sends every O2 sensor to 0 V)")]
    o2_switching: Annotated[dict[str, O2Swing], Doc("how the upstream O2 sensors switched, engine warm")]
    notes: Annotated[list[str], Doc(
        "facts about the recording. On the Jeep the two banks' catalyst temperatures are identical: the PCM's estimate, not sensors")]
    sustained_volts: Annotated[SustainedVolts, Doc("steady charging voltage")]


class Dip(TypedDict, total=False):
    t_s: Annotated[float, Doc("when", "s")]
    drop_rpm: Annotated[float, Doc("how far below the rpm around it", "rpm")]
    length_s: Annotated[float, Doc("how long", "s")]
    context: Annotated[dict[str, float], Doc("how far each other reading was from its own level at the deepest point")]


class Dips(TypedDict, total=False):
    threshold_rpm: Annotated[float, Doc("a dip is at least this deep", "rpm")]
    count: Annotated[int, Doc("dips found. One shorter than the sample interval is missed: then trust the misfire counters")]
    per_minute: Annotated[float | None, Doc("dips per minute")]
    events: Annotated[list[Dip], Doc("the first 40")]
    spacing_s: Annotated[Stats, Doc("time between dips; a small stdev means an even rhythm", "s")]
    mean_change_at_dip: Annotated[dict[str, float], Doc("average change of each reading at a dip")]


class Misfires(TypedDict):
    before: Annotated[float | None, Doc("the PCM's count before the run")]
    after: Annotated[float, Doc("after it")]
    new: Annotated[float | None, Doc("counted during the run")]


class IdleCheck(TypedDict, total=False):
    file: Annotated[str | None, Doc("the recording")]
    samples: Annotated[int, Doc("rows with an rpm")]
    too_few_samples: Annotated[bool, Doc("true: nothing could be worked out")]
    duration_s: Annotated[float, Doc("length", "s")]
    sample_rate_hz: Annotated[float | None, Doc("rows per second")]
    rpm: Annotated[Stats, Doc("engine speed", "rpm")]
    conditions: Annotated[dict[str, Stats], Doc("the other readings during the run")]
    dips: Annotated[Dips, Doc("rpm dips")]
    misfire_counters: Annotated[dict[str, Misfires], Doc("the PCM's own misfire counts, by cylinder")]
    baro_kpa: Annotated[float, Doc("barometric pressure", "kPa")]


class CodeState(TypedDict):
    mil_on: Annotated[bool | None, Doc("check engine light")]
    dtc_count: Annotated[int | None, Doc("stored codes")]
    pending: Annotated[list[str] | None, Doc("pending codes; null: not read")]


class EventCodes(TypedDict, total=False):
    stored: Annotated[list[str] | None, Doc("null: not read")]
    pending: Annotated[list[str] | None, Doc("null: not read")]
    permanent: Annotated[list[str] | None, Doc("null: not read")]


class CodeChange(TypedDict, total=False):
    t: Annotated[float, Doc("when the change was seen", "s")]
    before: Annotated[CodeState, Doc("the check before it")]
    mil_on: Annotated[bool | None, Doc("check engine light after the change")]
    dtc_count: Annotated[int | None, Doc("stored codes after the change")]
    codes: Annotated[EventCodes, Doc("every code, read at the change")]
    freeze_frame: Annotated[FreezeFrame | None, Doc("the freeze frame, read at the change")]
    codes_read_at_s: Annotated[float, Doc("the codes could only be read later, at this time", "s")]
    read_error: Annotated[str, Doc("why the codes could not be read")]


class CodeChecks(TypedDict):
    every_s: Annotated[float, Doc("time between checks", "s")]
    checks: Annotated[int, Doc("checks made; each is a row in codes.csv")]
    changes: Annotated[list[CodeChange], Doc("each change of the light, the count or the pending codes")]


class DriveNumbers(TypedDict, total=False):
    duration_min: Annotated[float | None, Doc("length", "min")]
    miles: Annotated[float | None, Doc("distance", "miles")]
    mpg_est: Annotated[float | None, Doc("mpg, whatever its source: see mpg_from", "mpg")]
    gallons_est: Annotated[float | None, Doc("fuel, same source", "gallons")]
    mpg_from: Annotated[Literal["pcm", "estimate"] | None, Doc("source of the mpg; compare only drives with the same one")]
    start_coolant_f: Annotated[int | None, Doc("coolant at the start", "°F")]
    warmup_min: Annotated[float | None, Doc("engine start to warm; null when it started warm or never got there", "min")]
    warmup_gallons_est: Annotated[float | None, Doc("fuel burned until warm", "gallons")]
    warmup_fuel_pct: Annotated[int | None, Doc("that as a share of the drive's fuel", "%")]
    idle_ltft: Annotated[float | None, Doc("long-term trim at warm idle, both banks", "%")]
    cruise_ltft: Annotated[float | None, Doc("long-term trim at cruise, both banks", "%")]
    idle_ltft_b1: Annotated[float | None, Doc("long-term trim, bank 1, warm idle", "%")]
    idle_ltft_b2: Annotated[float | None, Doc("long-term trim, bank 2, warm idle", "%")]
    idle_total_b1: Annotated[float | None, Doc("long plus short term, bank 1, warm idle", "%")]
    idle_total_b2: Annotated[float | None, Doc("long plus short term, bank 2, warm idle", "%")]
    cruise_ltft_b1: Annotated[float | None, Doc("long-term trim, bank 1, cruise", "%")]
    cruise_ltft_b2: Annotated[float | None, Doc("long-term trim, bank 2, cruise", "%")]
    cruise_total_b1: Annotated[float | None, Doc("long plus short term, bank 1, cruise", "%")]
    cruise_total_b2: Annotated[float | None, Doc("long plus short term, bank 2, cruise", "%")]
    idle_rpm_stdev: Annotated[float | None, Doc("how much the warm idle wanders", "rpm")]
    coast_mph_s: Annotated[float | None, Doc("median foot-off slow-down rate", "mph/s")]
    coast_late_minus_early: Annotated[float | None, Doc("second half of the drive minus the first", "mph/s")]
    trans_max_f: Annotated[int | None, Doc("highest transmission temperature (provisional scale)", "°F")]
    resting_v: Annotated[float | None, Doc("battery before the crank, at the port", "V")]
    cranking_min_v: Annotated[float | None, Doc("lowest while cranking, at the port", "V")]
    charging_after_s: Annotated[float | None, Doc("engine start to charging", "s")]
    running_avg_v: Annotated[float | None, Doc("average with the engine running, from the PCM", "V")]
    running_min_v: Annotated[float | None, Doc("lowest with the engine running, from the PCM", "V")]
    below_13v_s: Annotated[int | None, Doc("time under 13 V with the engine running", "s")]


class CrankAttempt(TypedDict, total=False):
    at_s: Annotated[float, Doc("when it began", "s")]
    resting_v: Annotated[float | None, Doc("just before this try", "V")]
    cranking_min_v: Annotated[float | None, Doc("lowest during it", "V")]
    crank_s: Annotated[float | None, Doc("its length; null: part of it was not seen", "s")]
    crank_s_at_most: Annotated[float, Doc("given with crank_s null: it was no longer than this", "s")]
    started: Annotated[bool, Doc("the engine ran after it")]
    after_running: Annotated[bool, Doc("true: this restart came after the engine had run and stopped (a stall)")]


class Cranking(TypedDict, total=False):
    resting_v: Annotated[float | None, Doc("battery at rest before the FIRST try, at the port", "V")]
    cranking_min_v: Annotated[float | None, Doc("lowest during the last try; null: every voltage reading in it was lost", "V")]
    crank_s: Annotated[float | None, Doc("length of the last try; null: part of it was not seen, see crank_s_at_most", "s")]
    crank_s_at_most: Annotated[float, Doc("given with crank_s null: it was no longer than this", "s")]
    lost_contact_s: Annotated[float, Doc("the crank knocked the adapter out for this long", "s")]
    before_ready: Annotated[bool, Doc("true: cranked while the codes were still being read, so the voltage was read only now and then")]
    attempts: Annotated[list[CrankAttempt], Doc(
        "every try, when there was more than one or a restart after a stall. The numbers beside it stay on the first start")]


class Charging(TypedDict):
    resting_v: Annotated[float | None, Doc("before the start, measured by the adapter at the port", "V")]
    cranking_min_v: Annotated[float | None, Doc("lowest while cranking, at the port", "V")]
    charging_means: Annotated[str, Doc("what counts as charging")]
    start_known: Annotated[bool, Doc("false: the recording began too long after the engine start to time anything from it")]
    first_reading_s: Annotated[float | None, Doc("engine start to the first PCM voltage; charging can't be seen sooner", "s")]
    seconds_to_charging: Annotated[float | None, Doc(
        "engine start until it was charging. null: it never charged (charging_seen false) or the start isn't known", "s")]
    charging_seen: Annotated[bool, Doc("it charged at some time in the recording")]
    running_avg_v: Annotated[float, Doc("average, engine running, as the PCM reads it", "V")]
    running_min_v: Annotated[float, Doc("lowest, same", "V")]
    running_max_v: Annotated[float, Doc("highest, same", "V")]
    below_13v_s: Annotated[int, Doc("time under 13 V, out of running_s", "s")]
    running_s: Annotated[int, Doc("time with the engine running", "s")]


class BankTrim(TypedDict):
    ltft: Annotated[float | None, Doc("long-term trim; positive: the PCM adds fuel because it sees lean", "%")]
    total: Annotated[float | None, Doc("long plus short term", "%")]


class TrimPart(TypedDict):
    seconds: Annotated[int, Doc("time the averages rest on; under 20 s is weak", "s")]
    b1: Annotated[BankTrim, Doc("bank 1: cylinders 1, 3, 5 on the Jeep; the only bank on the Trax")]
    b2: Annotated[BankTrim, Doc("bank 2: cylinders 2, 4, 6 on the Jeep")]


class FuelTrims(TypedDict):
    idle: Annotated[TrimPart, Doc("warm, settled idle")]
    cruise: Annotated[TrimPart, Doc("steady cruise, 25 mph or more")]


class CoastStretch(TypedDict):
    at_min: Annotated[float, Doc("when", "min")]
    from_mph: Annotated[float, Doc("speed at the start", "mph")]
    to_mph: Annotated[float, Doc("speed at the end", "mph")]
    seconds: Annotated[float, Doc("length", "s")]
    mph_per_s: Annotated[float, Doc("how fast it slowed", "mph/s")]
    half: Annotated[Literal["early", "late"], Doc("half of the drive")]


class CoastDown(TypedDict):
    stretches: Annotated[list[CoastStretch], Doc("each foot-off coast from about 45 to 25 mph")]
    left_out_braking: Annotated[int, Doc("stretches that slowed too fast to be coasting")]
    median_mph_s: Annotated[float | None, Doc("higher means it slowed faster", "mph/s")]
    early_median_mph_s: Annotated[float | None, Doc("first half of the drive", "mph/s")]
    late_median_mph_s: Annotated[float | None, Doc("second half of the drive", "mph/s")]
    missing: Annotated[str | None, Doc("why there are none")]
    caveat: Annotated[str, Doc("brakes, wind and grade are not in the data: compare drives on the same road only")]


class ColdSoak(TypedDict, total=False):
    checked: Annotated[bool, Doc("true: the drive started cold enough to check the scale")]
    why: Annotated[str, Doc("why not")]
    coolant_f: Annotated[int, Doc("coolant at the start", "°F")]
    intake_air_f: Annotated[int, Doc("intake air at the start", "°F")]
    trans_minus_air_f: Annotated[int, Doc("near 0 means the scale is right", "°F")]


class TransTemp(TypedDict):
    scale: Annotated[str, Doc("how the raw number is turned into a temperature")]
    provisional: Annotated[bool, Doc("true: the scale is not confirmed yet; cold_soak is the check")]
    first_f: Annotated[int, Doc("first reading", "°F")]
    first_at_s: Annotated[int, Doc("when", "s")]
    max_f: Annotated[int, Doc("highest", "°F")]
    cold_soak: Annotated[ColdSoak | None, Doc("first trans reading next to intake air and coolant after a cold soak")]


class FailedReading(TypedDict):
    key: Annotated[str, Doc("the reading's column in log.csv; it has gaps there")]
    name: Annotated[str, Doc("its full name")]
    failures: Annotated[int, Doc("requests that failed while the car still answered others; it rests a while after three in a row")]
    first_s: Annotated[float, Doc("first failure", "s")]
    last_s: Annotated[float, Doc("last failure", "s")]
    error: Annotated[str, Doc("the last error")]


class LastFailure(TypedDict):
    at_s: Annotated[float, Doc("when", "s")]
    error: Annotated[str, Doc("the error")]


class Sampling(TypedDict, total=False):
    readings_per_request: Annotated[int, Doc("6: six standard readings per request. 1: one by one. Tried at the start of each drive")]
    why: Annotated[str, Doc("why that way")]
    tested_at_s: Annotated[float, Doc("when it was tried", "s")]
    tested_with: Annotated[list[str], Doc("the readings it was tried on")]
    single_ms: Annotated[int, Doc("the test's readings one by one", "ms")]
    group_ms: Annotated[int, Doc("the same readings in one request", "ms")]
    last_failure: Annotated[LastFailure, Doc("the last grouped request that failed")]
    group_failures: Annotated[int, Doc("grouped requests that failed")]
    rows_per_s: Annotated[float | None, Doc("rows written per second, whole recording")]
    median_row_s_running: Annotated[float | None, Doc("time between rows, engine running", "s")]


class SelfTestReading(TypedDict):
    t: Annotated[float, Doc("when", "s")]
    took_s: Annotated[float, Doc("logging paused this long for it", "s")]
    incomplete: Annotated[list[str], Doc("readiness monitors still to run then")]


class SelfTestChange(TypedDict):
    monitor: Annotated[str, Doc("the part being tested")]
    test: Annotated[str, Doc("the test")]
    mid: Annotated[str, Doc("monitor number, hex")]
    tid: Annotated[str, Doc("test number, hex")]
    unit: Annotated[str, Doc("unit of the values")]
    values: Annotated[dict[str, float], Doc("its value at every reading: start, minutes in, end")]


class SelfTests(TypedDict, total=False):
    every_s: Annotated[float, Doc("Mode 06 and readiness are read again about this often during a drive", "s")]
    read_at: Annotated[list[str], Doc("the times of the readings")]
    readings: Annotated[list[SelfTestReading], Doc("each reading; all of it is in self-tests.jsonl")]
    changed: Annotated[list[SelfTestChange], Doc("each result that moved during the drive, a misfire count for example")]
    results_from: Annotated[str, Doc(
        "given when nothing could be read at the end: onboard_tests and readiness are from this newest reading")]


class VoltageDip(TypedDict, total=False):
    at_s: Annotated[float, Doc("when", "s")]
    from_v: Annotated[float, Doc("before it", "V")]
    low_v: Annotated[float, Doc("lowest", "V")]
    seconds: Annotated[float, Doc("length", "s")]
    still_down: Annotated[bool, Doc("true: still down after 20 s (a load left on), or when the record ended")]


class NoStart(TypedDict, total=False):
    seconds: Annotated[float, Doc("how long the key was on", "s")]
    first_v: Annotated[float | None, Doc("first voltage at the port", "V")]
    median_v: Annotated[float | None, Doc("median", "V")]
    lowest_v: Annotated[float | None, Doc("lowest", "V")]
    last_v: Annotated[float | None, Doc("last", "V")]
    highest_rpm: Annotated[int | None, Doc("highest engine speed; the engine never ran", "rpm")]
    dips: Annotated[list[VoltageDip], Doc("every drop over 0.3 V: a starter click shows, not only a crank")]
    end_reason: Annotated[str, Doc("why the record ended")]


class ItemWatch(TypedDict, total=False):
    file: Annotated[str, Doc("every answer: elapsed_s (same text as that row of log.csv), module, item, raw")]
    reads: Annotated[int, Doc("answers written")]
    items_read: Annotated[int, Doc("different items read on this drive")]
    errors: Annotated[int, Doc("requests that failed")]
    items: Annotated[int, Doc("unlabeled items the survey found, all told")]
    new: Annotated[int, Doc("items not looked at enough yet")]
    unsure: Annotated[int, Doc("read, not yet known to move or stay still")]
    moving: Annotated[int, Doc("items that changed: read often")]
    still: Annotated[int, Doc("3 or more reads on 2 or more drives and never changed: read now and then")]
    dropped: Annotated[int, Doc("failed 3 times in a row while the module answered others, or too slow")]
    error: Annotated[str, Doc("why the watch stopped early")]


class PidSearch(TypedDict, total=False):
    file: Annotated[str, Doc("every request of this drive: elapsed_s (same text as that row of log.csv; in a recorder's "
                             "drive the moment it was asked), module, request, result, raw")]
    requests: Annotated[int, Doc("requests sent on this drive")]
    answers: Annotated[int, Doc("of those, answered with data")]
    errors: Annotated[int, Doc("requests that failed")]
    entries: Annotated[int, Doc("published PIDs to try, counted once per computer asked")]
    answering: Annotated[int, Doc("answered at least once, all drives together, like the counts below")]
    refused: Annotated[int, Doc("the computer said it does not have it")]
    no_answer: Annotated[int, Doc("silent while the same computer answered others")]
    computer_silent: Annotated[int, Doc("that computer never answered anything")]
    left: Annotated[int, Doc("not asked often enough yet: the next drive carries on")]
    finished: Annotated[bool, Doc("nothing left to try. Those that answered are then read in turn")]
    error: Annotated[str, Doc("why the search stopped early")]


class Marker(TypedDict):
    t: Annotated[float, Doc("when", "s")]
    text: Annotated[str, Doc("the owner's note of what they changed, or the logger's own note of lost contact")]


class Segment(TypedDict):
    after_marker: Annotated[str, Doc("the marker this part follows")]
    from_s: Annotated[float, Doc("start", "s")]
    to_s: Annotated[float, Doc("end", "s")]
    samples: Annotated[int, Doc("rows")]
    means: Annotated[dict[str, float], Doc("averages of the main readings: compare the parts before and after a marker")]
    mpg: Annotated[float | None, Doc("mpg in this part", "mpg")]


class TireCorrection(TypedDict, total=False):
    tire_in: Annotated[float, Doc("the tires on the car", "in")]
    pcm_tire_in: Annotated[float, Doc("the size the car is set up for", "in")]
    speed_factor: Annotated[float, Doc("distance and mpg use speed times this; the speeds in log.csv are raw")]


# -- report.json --------------------------------------------------------------------------------


class _Always(TypedDict):
    """In every report, a recovered one too."""

    schema: Annotated[str, Doc("the layout of this file")]
    data_source: Annotated[Literal["vehicle", "simulator"] | None, Doc(
        "simulator: INVENTED data, never to be presented as a reading from the car. "
        "null: not recorded (a drive rebuilt after a power cut)")]
    generated_at: Annotated[str, Doc("when the report was written, UTC")]
    tool_version: Annotated[str, Doc("version of this program")]
    units: Annotated[str, Doc("units of the numbers here; convert to US units for the owner")]
    vehicle: Annotated[VehicleInfo, Doc("the car and the connection")]
    owner_notes: Annotated[str, Doc("what the owner typed about this recording")]
    check_engine_light_on: Annotated[bool | None, Doc("null: not read")]
    trouble_codes: Annotated[TroubleCodes, Doc("the code lists; null in any of them is NOT READ")]
    freeze_frame: Annotated[FreezeFrame | None, Doc("readings saved when a code set; null: none, or not read (see freeze_frame_read)")]
    freeze_frame_read: Annotated[bool, Doc("false: a null freeze_frame says nothing")]
    readiness: Annotated[Readiness, Doc("the emissions self-tests")]
    fuel_system_status: Annotated[str | None, Doc("open or closed loop when it was read")]
    snapshot: Annotated[dict[str, Reading], Doc("every reading, once")]
    manufacturer_readings: Annotated[list[ManufacturerReading], Doc("readings beyond standard OBD-II that the car answered")]
    onboard_tests: Annotated[list[OnboardTest], Doc("the PCM's own test results (Mode 06), misfire counts included")]


class BuiltFrom(TypedDict):
    file: Annotated[str, Doc("the journal's file")]
    journal: Annotated[int | None, Doc("version of the journal's format")]
    drive_id: Annotated[str | None, Doc("the Pi's name for the drive")]
    logger_version: Annotated[str | None, Doc("version of the logger that recorded it")]
    logger_build: Annotated[str | None, Doc("build of the logger that recorded it")]


class Report(_Always, total=False):
    """report.json and idle-report.json."""

    built_from: Annotated[BuiltFrom, Doc("given when the PC built this report from the drive's journal")]
    not_built_from_the_journal_yet: Annotated[list[str], Doc("parts such a report leaves out: missing here, not 'none'")]

    vehicle_data_read_at: Annotated[str | None, Doc("when codes, readiness and Mode 06 were read, and whether at the start or the end")]
    recovered_after_power_loss: Annotated[bool, Doc("true: power was cut during the drive, so this was built from the log alone")]
    snapshot_source: Annotated[str, Doc("given when the snapshot is the last recorded values, not a fresh read")]
    fuel_economy: Annotated[FuelEconomy | None, Doc("mpg, whole drive and by speed")]
    idle_check: Annotated[IdleCheck, Doc("the result of an idle check")]
    log: Annotated[Log, Doc("statistics of the recording")]
    not_reported: Annotated[list[Named], Doc(
        "readings the car lists but answered with 'no data' (0xFFFF) or never answered: treat them as not available")]
    sampling: Annotated[Sampling, Doc("how the standard readings were asked for, and how often")]
    tire_correction: Annotated[TireCorrection, Doc("given when tire sizes are set")]
    code_checks: Annotated[CodeChecks, Doc("the check engine light and codes, looked at every 30 s")]
    drive: Annotated[DriveNumbers, Doc("one number each, to compare drives; also in all-drives.csv")]
    cranking: Annotated[Cranking | None, Doc("the battery check; null unless the recording began with the engine off and it was cranked")]
    crank_contact_gaps: Annotated[list[Gap], Doc("gaps in the data because the crank knocked the adapter out")]
    contact_gaps: Annotated[list[Gap], Doc("gaps of up to 10 s with the engine running that the recording carried on through")]
    contact_lost_at_s: Annotated[float, Doc("where the answers stopped for good; every ordinary key off has it", "s")]
    readings_failed: Annotated[list[FailedReading], Doc("requests that failed while the car still answered others")]
    fuel_trims: Annotated[FuelTrims, Doc("fuel correction per bank, warm idle next to cruise")]
    coast_down: Annotated[CoastDown, Doc("foot-off slow-down rate, 45 to 25 mph")]
    trans_temp_b010: Annotated[TransTemp | None, Doc("the Jeep's transmission temperature (22 B010)")]
    charging: Annotated[Charging | None, Doc("battery and charging voltage; null: no voltage with the engine running")]
    self_tests: Annotated[SelfTests, Doc("Mode 06 and readiness read again during the drive")]
    key_on_no_start: Annotated[NoStart, Doc("given when the engine never ran; every voltage reading is in voltage.csv")]
    item_watch: Annotated[ItemWatch, Doc("the unlabeled items read on this drive")]
    pid_search: Annotated[PidSearch, Doc("Trax: published PIDs tried on this car, see pid-search.md")]
    markers: Annotated[list[Marker], Doc("notes with a time")]
    segments_between_markers: Annotated[list[Segment], Doc("averages before and after each marker")]


# -- pi-drive.json (meta.json on the Pi) ------------------------------------------------------------


class PiHealth(TypedDict):
    file: Annotated[str, Doc("the full record, one line per event")]
    cpu_temp_max_c: Annotated[float | None, Doc("the Pi's processor", "°C")]
    cpu_temp_min_c: Annotated[float | None, Doc("the Pi's processor", "°C")]
    flags_seen: Annotated[list[str] | None, Doc("low voltage and temperature flags during the drive; null: not readable")]
    flags_since_boot: Annotated[list[str] | None, Doc("the same since the Pi started")]
    adapter_resets: Annotated[int, Doc("times the adapter was set up again")]
    adapter_reopened: Annotated[int, Doc("times its USB port was opened again")]
    adapter_not_back: Annotated[int, Doc("tries that failed")]
    logger_starts_since_boot: Annotated[int | None, Doc("more than 1: the logger restarted")]
    pi_up_s: Annotated[float | None, Doc("how long the Pi had been on", "s")]
    warnings: Annotated[int, Doc("warnings and errors the logger wrote during the drive")]


class JournalInfo(TypedDict, total=False):
    lines: Annotated[int, Doc("lines in it")]
    bytes: Annotated[int | None, Doc("size before it was packed; null: not counted, power was cut", "bytes")]
    error: Annotated[str | None, Doc("why it is not whole; null: nothing went wrong")]
    file: Annotated[str | None, Doc("its file; null: none was saved")]


class PiDrive(TypedDict, total=False):
    drive_id: Annotated[str, Doc("the Pi's name for the drive")]
    kind: Annotated[str, Doc("given when it is not a drive: a no start, a survey")]
    start_epoch: Annotated[float, Doc("start, seconds since 1970", "s")]
    end_epoch: Annotated[float, Doc("end, seconds since 1970", "s")]
    duration_s: Annotated[float, Doc("length", "s")]
    samples: Annotated[int | None, Doc("rows in log.csv; null: the recorder made it, and the PC makes the rows")]
    recorder: Annotated[int, Doc(
        "given when the recorder (recorder.py) made the recording, with its version. The Pi kept the journal and nothing else; "
        "the PC made log.csv, the report, voltage.csv, codes.csv and items.csv from it when the drive arrived. The recording "
        "runs from key on to key off, so it can hold more than one engine start and time with the engine off. Its codes were "
        "read during the recording, not after it")]
    item_watch: Annotated[ItemWatch, Doc("the unlabeled items the recorder read; the PC puts it in the report")]
    pid_search: Annotated[PidSearch, Doc("Trax: the PIDs the recorder tried; the PC puts it in the report")]
    end_reason: Annotated[str, Doc(
        "why the recording ended. 'key off' can follow a dead engine: once rpm has read 0 for 2 s, a speed from before that is ignored. "
        "'carried on in the next recording': a recorder's journal was full (about 6 hours), and the same drive goes on in the "
        "next folder with a few seconds between them")]
    started_at_key_on: Annotated[bool, Doc("the recording began with the engine off")]
    engine_started: Annotated[bool, Doc("the engine ran")]
    clock_synced_at_start: Annotated[bool | None, Doc("the Pi knew the right time when the drive began")]
    clock_corrected_s: Annotated[float, Doc(
        "the Pi's clock was corrected by this much during the drive: log.csv's timestamp jumps there, elapsed_s is right", "s")]
    error: Annotated[str | None, Doc("an error of the recorder")]
    recovered: Annotated[bool, Doc("true: power was cut mid-drive. The report is from the log alone: no codes, readiness or snapshot")]
    logger_version: Annotated[str, Doc("version of the logger")]
    pi: Annotated[str, Doc("the Pi's name")]
    pi_health: Annotated[PiHealth | None, Doc("how the Pi itself did; null: no health log")]
    continues: Annotated[str, Doc(
        "given when this recording carries on from another whose journal was full: that one's drive_id. The two are one drive")]
    journal: Annotated[JournalInfo, Doc("the drive's journal; not there when it was off or the drive was recovered")]


# -- the other files, and columns that need a word -----------------------------------------------------

FILES: dict[str, str] = {
    "report.md": "the report for reading; start here",
    "report.json": "the same data for a program; `wrangler-obd explain` lists its fields",
    "journal.jsonl.gz": "Pi drives only: every request to the adapter and its raw reply, with the time (journal.py reads it). Use it "
                        "when a formula is in doubt. journal.jsonl: power was cut",
    "from-journal/": "log.csv and the report built again from the journal by `wrangler-obd from-journal --write`. The Pi's own files "
                     "stay the ones to read until the owner says otherwise",
    "log.csv": "every sample, metric. Speeds are raw (no tire correction). A blank cell was not read on that pass. In a "
               "recorder's drive (pi-drive.json has `recorder`) the PC made it, and a row begins at each engine speed reading",
    "pi-drive.json": "Pi drives only: how the recording went and why it ended",
    "pi-health.jsonl": "Pi drives only: the Pi's temperature, power flags, adapter resets, restarts and messages",
    "codes.csv": "the check engine light, code count and pending codes every 30 s; 'not read' is not 'none'",
    "code-events.json": "every code and the freeze frame, saved at the moment something changed",
    "self-tests.jsonl": "Mode 06 and readiness, read about every 10 minutes during the drive",
    "voltage.csv": "every voltage reading from key on until the engine ran",
    "items.csv": "answers of the engine computer's unlabeled items, for `wrangler-obd decode`. In a recorder's drive it also "
                 "holds the module readings that are columns of log.csv and the answers to the PID search",
    "report-not-built.txt": "a recorder's drive whose files the PC could not make from the journal, and why. The journal is "
                            "whole; the receiver tries again each time it starts",
    "pid-search.md": "Trax: which published PIDs the car answers, all drives so far. Names and formulas come from lists for "
                     "other cars and are unproven here",
    "pid-search.csv": "the same for every PID tried: status, last raw answer, formula, where it is listed",
    "pid-answers.csv": "every request of the PID search on this drive: answer, refused, silent or error, and the raw bytes",
    "markers.json": "notes with a time",
    "drive-notes.txt": "what the owner wrote about the drive",
    "all-drives.csv": "in the data folder: one row per recording, oldest first, US units. Blank: not measured or not read. "
                      "'none' under a code column: read and empty (before 2026-12-24 a failed read could also be saved as empty)",
    "repair-log.csv": "in the data folder: what was done to the car and when. The owner writes it: never change it",
    "decoder/decoder-report.md": "what the unlabeled items follow, from `wrangler-obd decode`. Fit numbers only, no names. A match "
                                 "needs several drives and an independent check before it becomes a named reading",
}

LOG_COLUMNS: dict[str, str] = {
    "fuel_status": "open or closed loop, the PCM's code: 1 open loop (cold), 2 closed, 4 open loop for load or fuel cut on "
                   "deceleration, 8 and 16 faults",
    "elapsed_s": "seconds since the recording began; always right, unlike timestamp when the Pi's clock was corrected",
}

DECODER_CLASSES: dict[str, str] = {
    "match": "straight-line fit to a known reading, r 0.97 or better",
    "possible": "the same with r 0.85 to 0.97",
    "state": "2 to 8 values that split a reading, such as a gear against rpm per mph",
    "counter": "only counts up",
    "learned": "steady in a drive, different between drives",
    "flags": "one bit that goes with a reading",
    "unexplained": "moves, and follows nothing known",
    "text": "letters or digits",
    "still": "never changed",
}

DOCUMENTS: dict[str, Any] = {"report.json": Report, "pi-drive.json": PiDrive}


# -- checking a document ---------------------------------------------------------------------------------


def _is_struct(tp: Any) -> bool:
    return isinstance(tp, type) and issubclass(tp, dict) and hasattr(tp, "__required_keys__")


def _plain(tp: Any) -> Any:
    return get_args(tp)[0] if get_origin(tp) is Annotated else tp


def _options(tp: Any) -> tuple:
    tp = _plain(tp)
    return get_args(tp) if get_origin(tp) in (Union, types.UnionType) else (tp,)


def problems(value: Any, tp: Any = Report, path: str = "") -> list[str]:
    """What in ``value`` doesn't fit the definition ``tp``; [] when all of it does."""
    tries = [_mismatch(value, t, path) for t in _options(tp)]
    return min(tries, key=len) if all(tries) else []


def _mismatch(value: Any, tp: Any, path: str) -> list[str]:
    here = path or "the document"
    if tp is None or tp is type(None):
        return [] if value is None else [f"{here}: {value!r} where null is expected"]
    origin = get_origin(tp)
    if origin is Literal:
        return [] if value in get_args(tp) else [f"{here}: {value!r} is not one of {', '.join(map(str, get_args(tp)))}"]
    if _is_struct(tp):
        if not isinstance(value, dict):
            return [f"{here}: {type(value).__name__} where {tp.__name__} is expected"]
        hints = get_type_hints(tp, include_extras=True)
        out = [f"{path + '.' if path else ''}{k}: not defined in report_fields.py ({tp.__name__})" for k in value if k not in hints]
        out += [f"{path + '.' if path else ''}{k}: missing" for k in sorted(tp.__required_keys__) if k not in value]
        for k, v in value.items():
            if k in hints:
                out += problems(v, hints[k], f"{path + '.' if path else ''}{k}")
        return out
    if origin is dict:
        if not isinstance(value, dict):
            return [f"{here}: {type(value).__name__} where a dict is expected"]
        return [p for k, v in value.items() for p in problems(v, get_args(tp)[1], f"{here}.{k}")]
    if origin is list:
        if not isinstance(value, (list, tuple)):
            return [f"{here}: {type(value).__name__} where a list is expected"]
        return [p for v in value for p in problems(v, get_args(tp)[0], f"{here}[]")]
    ok = isinstance(value, tp) or (tp is float and isinstance(value, int))
    if isinstance(value, bool) and tp is not bool:
        ok = False
    return [] if ok else [f"{here}: {type(value).__name__} where {tp.__name__} is expected"]


# -- explaining a field ------------------------------------------------------------------------------------


def fields(tp: Any = Report, path: str = "") -> Iterator[tuple[str, Doc]]:
    """(path, meaning) of every field, the ones inside others too. ``[]`` marks a list, ``*`` any key."""
    for part in _options(tp):
        origin = get_origin(part)
        if origin is list:
            yield from fields(get_args(part)[0], path + "[]")
        elif origin is dict:
            yield from fields(get_args(part)[1], path + ".*")
        elif _is_struct(part):
            for name, hint in get_type_hints(part, include_extras=True).items():
                here = f"{path}.{name}" if path else name
                doc = next((x for x in get_args(hint)[1:] if isinstance(x, Doc)), Doc(""))
                yield here, doc
                yield from fields(hint, here)


def _line(name: str, doc: Doc) -> str:
    return f"{name}{f' ({doc.unit})' if doc.unit else ''}: {doc.meaning}"


def explain(name: str = "") -> list[str]:
    """Lines saying what ``name`` means: a field or its path, a file, a log column or a decoder class.

    Without a name: the files and the top-level fields of each document."""
    if not name:
        out = ["Files"] + [f"  {k}: {v}" for k, v in FILES.items()]
        for title, tp in DOCUMENTS.items():
            out += ["", title] + [f"  {_line(p, d)}" for p, d in fields(tp) if "." not in p and "[" not in p]
        return out
    wanted = name.strip().replace("[]", "").removeprefix("report.json.").removeprefix("pi-drive.json.")
    out = [f"{wanted}: {FILES[wanted]}"] if wanted in FILES else []
    if wanted in DOCUMENTS:
        out += [f"  {_line(p, d)}" for p, d in fields(DOCUMENTS[wanted]) if "." not in p and "[" not in p]
    if wanted in LOG_COLUMNS:
        out.append(f"log.csv {wanted}: {LOG_COLUMNS[wanted]}")
    if wanted in DECODER_CLASSES:
        out.append(f"decoder class {wanted}: {DECODER_CLASSES[wanted]}")
    for title, tp in DOCUMENTS.items():
        every = [(p, p.replace("[]", ""), d) for p, d in fields(tp)]
        exact = [x for x in every if x[1] == wanted]
        for path, bare, doc in exact or [x for x in every if x[1].endswith("." + wanted)]:
            out.append(f"{title} {_line(path, doc)}")
            out += [f"  {_line(p, d)}" for p, b, d in every if b.startswith(bare + ".")]
    return out
