# Agent playbook

This file is for an AI coding agent (Claude Code, Codex, or similar) helping the owner
diagnose a **2010 Jeep Wrangler JK, 2-door, 3.8L V6, 42RLE automatic** with this tool.
The owner is not a programmer. Run the commands for them, read the output files, and
explain what you find in plain language.

**Second vehicle.** The owner's household also has a **2019 Chevrolet Trax** (1.4L turbo
LUV, 6-speed automatic, AWD, no auto stop/start). Pass `--vehicle trax` to every command
for it (or use `Trax Diagnostics.pyw`, which saves under `Documents/trax-data`). Everything
in the playbooks below about the 3.8L, the 42RLE, banks and 7E1 is Jeep-only; the Trax is a
four-cylinder (one bank) whose transmission computer should answer at 7E2. Its extra readings
in `extras.py` (`TRAX`) are unconfirmed candidates. The ground rules apply to both cars.

## Ground rules

- Everything here except `clear` only reads from the truck. Never run `clear` unless the
  owner asks for it: it erases the freeze frame, readiness monitors and Mode 06 results,
  which are evidence. Save a `report` first.
- Never ask the owner to watch a laptop while driving. Start a recording, drive, stop, read.
- `scan` and `pedal` are for a parked truck with the key on and the engine off.
- This tool cannot change the engine tune, and nothing here should be used to defeat
  emissions controls.
- `bench` (docs/bench.md) answers OBD requests as a pretend engine computer. It is for
  the desk only: never connect the bench Feather to the truck, never run `bench` on the
  Pi, and never weaken `bench/guard.py`.
- Say what you measured and what you are inferring. Simulator output (`--sim`) is invented
  data and must never be presented as a reading from the truck.

## Setup (Windows)

1. `pip install -e .` in this folder (Python 3.10+).
2. Plug the OBDLink EX into the port under the dash, left of the steering column, and
   into the laptop. Turn the key to ON.
3. `wrangler-obd ports` lists COM ports. Use the adapter's port below in place of `COM3`.
4. `wrangler-obd --port COM3 info` should show the VIN and "ISO 15765-4 CAN (11 bit, 500 kbaud)".

If it cannot connect: check the key is on, try another USB port, and pass `--baud 115200`.

## The app

The owner prefers not to type commands. Point them to `Wrangler Diagnostics.pyw`, which
runs every step below from buttons and saves each run in its own folder under
`Documents/jeep-data`, with a "Make ZIP to send" button. Use the commands below only when
you are running things for them yourself.

The app's Dashboard tab records everything the truck answers and saves a folder named
`monitor-<date>` with `report.md`, `report.json`, `log.csv` and `markers.json`.
**The app and the Pi collect, parse and tidy; they do not judge.** There are no likely
causes, findings, verdicts or "readings" in the reports (owner's choice, 12/2026): all
evaluation is yours. The only pass/fail is the PCM's own (Mode 06, readiness, codes).
`code_checks` lists the check engine light, stored code count and pending codes read every
30 s while recording (`codes.csv`); on any change, every code and the freeze frame were
saved at that moment (`code-events.json`; when they could only be read later, `codes_read_at_s`
says when). A code list that is null in `trouble_codes` or a change ("not read" in `report.md` and
`codes.csv`) got no answer: that is not "no codes". `readings_failed` lists requests that failed
while the truck still answered others; each rests for a while after three failures in a row, so
it has gaps in `log.csv`. `markers` are the owner's notes of what they changed and
when, and `segments_between_markers` holds the averages before and after each one.
Codes, readiness and Mode 06 are read before recording starts and again at the end;
`vehicle_data_read_at` says which copy is in the report. Readiness and Mode 06 are also read
about every 10 minutes during the drive (`self-tests.jsonl`): `self_tests.changed` lists each
result that moved with its value at every reading, and when nothing could be read at the end
the newest reading is the one in the report (`self_tests.results_from`). `not_reported` lists readings the
truck says it supports but answered with "no data" (0xFFFF), so treat them as unavailable.
`tire_correction` gives the speed factor used for distance and mpg (log.csv speeds are raw).
The idle segment is warm, settled idle with the foot off the pedal, and the cruise segment
leaves out coasting (fuel cut sends every O2 sensor to 0 V). On this truck the catalyst
temperatures are the PCM's estimate (both banks identical), not sensor readings.
`drive` holds the per-drive numbers the Drive history chart compares (mpg, warm-up
minutes and fuel share, idle and cruise long-term fuel correction, idle rpm spread), and
`cranking` the battery check (null unless the recording began with the engine off). Mode 06
results carry `checks` (what the test is for), `result` (the PCM's pass/FAIL with the value
and limits) and `limit_used_pct` (how far toward the limit, 0 to 100).
`charging` has the resting and cranking voltage (adapter, at the port) next to the PCM's own
voltage with the engine running: `seconds_to_charging` (from the engine start until 13.0 V held
for 3 s; null when never or when the start isn't known), average, lowest, highest, and
`below_13v_s` of `running_s`.
`fuel_trims` puts long-term and total trim per bank at warm idle next to steady cruise (25 mph+).
`coast_down` lists foot-off coasts from about 45 to 25 mph with the slow-down rate (mph/s),
early versus late in the drive (`missing` says why there are none). No brake pedal, wind or
grade in the data, so compare drives on the same road. `trans_temp_b010.cold_soak` gives the
first trans reading next to intake air and coolant on a cold-soak start (the scale check). `drive` carries the per-bank
trims, `coast_mph_s` and `trans_max_f` for the Drive history charts.

**In-Jeep logger drives** start at key on (engine off), so `cranking` is filled on the Pi too.
`sampling` in the report says whether the standard readings were asked for six per request or one
by one on that drive (tried at the start of each), and how many rows per second came of it.
`pi_health` in `pi-drive.json` sums up `pi-health.jsonl`: the Pi's temperature, low-voltage flags,
adapter resets, restarts and the logger's messages during the drive. An `end_reason` of "key off"
can follow a dead engine: once rpm has read 0 for 2 s, a speed from before that is ignored.
The Pi's green light: solid = reading codes (wait), blink code 13 (1 long, 3 short) = ready to
crank, heartbeat = recording. A crank that knocked the adapter out shows `lost_contact_s` in
`cranking` (its `cranking_min_v` may be null) and gaps in `crank_contact_gaps`. After more than
one try, `cranking.attempts` lists each (`cranking` itself describes the last one, with the resting
voltage from before the first). Attempts with `after_running` came after the engine had run and
stopped (a stall); `cranking` itself stays on the first start. `crank_s` null with
`crank_s_at_most`: nothing was read for part of the crank, so its length is not known.
`before_ready`: cranked while the codes were still being read, so
the voltage was read only now and then. `contact_gaps` are gaps of up to 10 s with the engine
running that the recording carried on through; `contact_lost_at_s` is where the answers stopped for
good (every ordinary key off has it). `clock_corrected_s` in `meta.json`: the Pi's clock
was corrected by that much during the drive, so log.csv's `timestamp` jumps there; `elapsed_s` is right.
Folders named `... no start` are key ons whose engine never ran: `key_on_no_start` has the
voltage numbers and every drop over 0.3 V, `voltage.csv` every reading. The full survey is off; a one-time parked session finishes the mapping: the
owner presses **Run the survey at the next idle** on the app's In-Jeep logger tab (the Pi
picks it up at its next check-in and the tab says "Ready"), then idles the truck parked; it
stops when mapping is done or the truck moves. `sudo systemctl start wrangler-survey-once`
on the Pi does the same by hand.

The Pi updates its own logger from the PC's copy (`piupdate.py`) when home, idle and
with every drive sent; check-ins report `logger_build`, `update` and
`update_rolled_back`, plus `drives_not_sendable` (a drive and why), `recordings_set_aside` and
`settings_problem` when there is one. An update stays on trial until it has recorded something.
During a drive, `python3 -m wrangler_obd.live ask ...` on the Pi
is answered by the logger between passes (read requests and `ATSH` only), with no need
to stop it; ask the owner before any SSH to the Pi.

## Commands and what to read

| Goal | Command | Read |
|---|---|---|
| Full health check | `wrangler-obd --port COM3 report --out reports/<date> --duration 300 --notes "<symptom>"` | `report.md`, then `report.json` |
| Idle stumble or roughness | `wrangler-obd --port COM3 idle --out reports/<date>-idle --notes "<conditions>"` | `idle-report.md` |
| Codes only | `wrangler-obd --port COM3 dtc` | terminal |
| Why a code set | `wrangler-obd --port COM3 freeze` | terminal |
| Emissions readiness | `wrangler-obd --port COM3 readiness` | terminal |
| Misfire counts, catalyst, O2, EVAP tests | `wrangler-obd --port COM3 tests` | terminal |
| Pedal to throttle curve | `wrangler-obd --port COM3 pedal --out reports/<date>-pedal` | `pedal-map.md` |
| Find hidden data (trans temp) | `wrangler-obd --port COM3 scan --out scans/<label>.json --label "<conditions>"` | the JSON |

Report numbers are metric. Convert for the owner (°F, mph, psi).

## Playbook: stumble at idle

1. Baseline: engine fully warm (coolant above 85 °C), Park, A/C off, stereo off. Run `idle`.
2. Repeat, changing one thing per run and saying so in `--notes`: in Drive with the brake
   held; A/C on; stereo on at volume (the owner has a 750 W amplifier, so watch voltage).
3. In each `idle-report.md` look at, in order:
   - **PCM misfire counters.** New counts on one cylinder point at that cylinder's plug,
     coil pack tower, wire or injector. Counts spread over cylinders point at something shared.
   - **Rhythm.** Evenly spaced dips suggest something cycling (EVAP purge, A/C clutch, fan).
   - **Bank.** Bank 1 holds cylinder 1 (the odd cylinders), bank 2 the even ones. One
     upstream O2 sensor going lean at each dip, or long term trims that differ between banks.
   - **EVAP purge and EGR.** Purge stepping at each dip points at the purge valve or a
     saturated canister. Any commanded EGR at idle, or dips with EGR closed that clear up
     when the EGR valve is unplugged, points at a leaking EGR valve (common on the 3.8L).
   - **Fuel trims.** Lean at idle but normal at cruise (compare with a `report` drive)
     suggests a vacuum leak. Lean everywhere suggests fuel delivery or the MAP sensor.
   - **Voltage** sagging at the dips suggests electrical load or charging.
4. A dip shorter than the sample interval can be missed. If the owner feels a stumble the
   log does not show, trust the misfire counters and say that the sampling may be too slow.
5. Give the owner a ranked list of likely causes with the evidence for each and the next
   cheap check, not a parts list.

## Playbook: finding transmission temperature

`report` already tries three known variants (see `extras.py`, from the OBDb signal set) and
lists any that answer under "Manufacturer readings". If one answers, confirm it: it should
read near ambient after sitting overnight and 70-95 °C after a drive. Then set
`confirmed=True` on that entry and delete the variants that did not answer.

**Found on the owner's 2010 (live session, 2026-12-10):** engine computer 7E0, service 22
B010, two bytes, e.g. `21 62`. It answers only after a tester present that asks for a reply
(`3E01`; the engine computer refuses `3E00` with 7F 3E 12), and it moved with coolant with a
lag (fan cycle), in steps of 12 counts. Logged on every drive as `x_trans_temp_b010`, using
both bytes / 64 = °F (stored in °C like every reading; raw = °F × 64). That scale fits both
readings so far (134 °F after a long warm session, 101 °F 7.5 minutes after a cold start) but
is **provisional** until a cold-soak key-on reading lands near the outside air temperature:
`report.json` → `trans_temp_b010.cold_soak` makes that check automatically on any drive that
starts cold-soaked. Nothing answers at 7E1: on the 2010 the engine computer runs the 42RLE.

The same wake-up opens about 1,800 other service-22 items in the engine computer (blocks 01-07,
11, 20, 2A, 30, 80, 9E, 9F, B0, B1, D0). The ABS module answers at 784 (replies 785) with
service 21 and 1A only, and its multi-frame replies need `ATFCSH784 ATFCSD300000 ATFCSM1`.

If none answers, find it on the truck:

1. Cold (sat overnight), key on, engine off: `scan --out scans/cold.json --label cold`.
2. After a 30 minute drive, key on, engine off: `scan --out scans/hot.json --label hot --compare scans/cold.json`.
3. The temperature is an item that moved from near ambient to roughly 70-95 °C. Try the
   usual encodings on the changed items: one byte minus 40; two bytes divided by 10, 16 or 64;
   and the same in °F.
4. If service 21 shows nothing plausible, repeat with `--service 22` (slow: up to an hour,
   so consider a battery charger) or `--module engine`.
5. Once found, add it to the code as a named reading and record in the README which
   identifier it was and how it was confirmed.

## Playbook: throttle response

A throttle controller box sits between the pedal and the PCM and makes the pedal signal
rise faster, so the same foot movement asks for more throttle. It does not add power or
change the tune. This tool can measure the effect but cannot create it: `pedal` records the
pedal-to-throttle curve. Record it stock, and again with any change, and compare the tables.
Changing the curve itself needs either that kind of inline hardware or a PCM tune written
with a dedicated flash tool, both outside this project.

## Playbook: fuel economy

The owner's main goal is better fuel economy. `fuel_economy` in a recording's `report.json` has
mpg split by speed band. `source` says where the fuel comes from: "pcm" is the PCM's own fuel mass
per injection (22 0255), used as it is (owner's choice 12/2026: no correction factor); "estimate" is
worked out from air flow, for older drives, the Trax and `report --duration`. Never compare one with
the other. The unit of the PCM's number (mg) is inferred; `air_flow_estimate_gallons` beside it and
a tank of gas are the checks. `fuel_status` in log.csv is the PCM's open/closed loop code
(1 open loop cold, 2 closed, 4 open loop for load or fuel cut on deceleration, 8 and 16 faults), and
`fuel_cut_s` the time the fuel mass read zero with the engine turning. Before comparing anything:

1. Set `--speed-factor` from a GPS check at a steady 60 mph. The truck is on the factory
   size, 255/70R18 (32.1 in, 647 revolutions per mile), and its cruise rpm in overdrive
   (about 1,930 at 69 mph) fits a 3.73 axle with them, so expect a factor close to 1.0.
   The axle tag on the rear diff cover would confirm the ratio.
2. Compare like with like: same route, warm engine, similar weather. Look at the share of
   fuel burned while stopped, fuel trims, coolant temperature reaching 90 °C (a thermostat
   stuck open costs mileage), and upstream O2 sensor switching.

## Code layout

See "Layout" in `README.md`. Tests: `pip install -e .[dev]` then `pytest -q`. Every feature
must work against the simulator (`--sim`) so it can be tested without the truck.

## Drives from the in-Jeep Pi

Folders named `<date> <time> jeep drive` in `Documents/jeep-data` were recorded by the
Raspberry Pi logger (see `docs/raspberry-pi.md`), not by the laptop. Read them like any
other recording: `report.md`, then `report.json`. `pi-drive.json` says why the recording
ended. `"recovered": true` means power was cut mid-drive, so the report was built from
the log alone, without codes, readiness or a vehicle snapshot. `drive-notes.txt`, when there, is
what the owner wrote about that drive.

`journal.jsonl.gz` (drives from late 12/2026 on, once the Pi had this version; `journal.jsonl` when power was cut) is every
request the Pi sent to the adapter and the reply exactly as it came back, one JSON line each, with
the time (`journal.py` describes the lines and reads them: `journal.read(path)`). `log.csv` holds
values after their formulas; the journal holds what the truck said, so a reading can be worked out
again when a formula is in doubt. Its header says `"source": "vehicle"` or `"simulator"`. `journal`
in `pi-drive.json` says how many lines it has and, in `error`, why it is not whole when it isn't.

`wrangler-obd from-journal "<drive folder>"` builds `log.csv` and the report again from that journal
alone and compares them with the Pi's own: how many of the values in `log.csv` it found in the journal
(all of them, if the journal is whole), and which parts of the report are the same, moved a little,
or different. `--write` puts the built files in a `from-journal` folder inside the drive's folder;
the Pi's files are never changed. The Pi's files stay the ones to read until the owner says the
journal-built ones take over. A report built this way says so (`built_from`), names what it does
not work out yet (`not_built_from_the_journal_yet`), and carries the journal's `data_source`.

A recording whose `pi-drive.json` has `"recorder": 1` was made by the recorder (`recorder.py`): the
Pi kept the journal and nothing else, and the PC made `log.csv`, `report.md`, `report.json`,
`voltage.csv`, `codes.csv` and `items.csv` from it when the drive arrived (the report's
`built_from` says so). Such a recording runs from key on to key off, so it can hold more than one
engine start, and time with the key on and the engine off. Its codes were read during the
recording, not after it: the report says how many seconds before the end the last look was. A row
of its `log.csv` begins at each engine speed reading, and `items.csv` also holds the readings that
are columns of `log.csv`. If `report-not-built.txt` is in the folder, the PC could not make the
files; the journal is whole, and `wrangler-obd from-journal "<drive folder>" --write` tries again
(into the `from-journal` folder). The file of each car (`cars/`) says whether the recorder is used
on it: the Jeep yes, the Trax not yet.

Start with two tables in the data folder. `all-drives.csv` has one row per recording, oldest
first, in US units: mpg and `mpg_from`, trims, voltages, codes and how it ended. A blank cell was
not measured or not read; "none" under the codes means read and empty (in drives from before
2026-12-24 a failed read could also be saved as empty). `repair-log.csv` is what was done to
the car, so compare drives before and after its dates. The owner writes it; don't change it.

## Hidden engine data (item watch and decoder)

The survey found about 1,800 service-22 items in the engine computer (plus about 100
service-21 items and the ABS module's 21 items) without saying what they are. On every
normal drive the Pi reads ten of them per pass until each has been screened, then three, right after the standard readings
(`itemwatch.py`), and writes each answer to `items.csv` in the drive folder:
`elapsed_s,module,item,raw`, where `elapsed_s` is the same string as that pass's row in
`log.csv`. `report.json` → `item_watch` counts what was read. On the Pi each item moves
from new to unsure, then moving (it changed; re-read often), still (3+ reads on 2+ drives,
never changed; re-read now and then) or dropped (3 failures in a row while its module
answered other items, or a "busy, answer coming" reply). That state is kept in
`/var/lib/wrangler/itemwatch/state.json`; delete it to start over. Settings in
`/etc/wrangler-logger.json`: `item_watch` (on), `item_watch_per_pass` (10) and
`item_watch_modules` (empty: all). It only reads items the survey has already mapped.

On the PC, `wrangler-obd decode` (or the **Hidden engine data** card on the app's
In-Jeep logger tab; it runs only when its button is pressed) pairs every answer with its
pass's readings over the 30 most recent drives and writes `decoder/decoder-report.md` and
`.json` in `Documents/jeep-data`. Each item gets one class: `match` (straight-line fit,
r ≥ 0.97, shown as the tidiest formula, e.g. `AB / 64 = °F`), `state` (2 to 8 values that
split a reading, such as a gear against `rpm_per_mph`), `counter`, `learned` (steady in a
drive, different between drives), `flags` (one bit that goes with a reading), `possible`
(r 0.85 to 0.97), `unexplained`, `text` or `still`. The report gives fit numbers only, no
labels: naming an item is your call. One warm-up drive makes
every temperature, the run time and the fuel level move together, so a match needs several
drives and a check against something independent (a cold-soak reading, a GPS speed, a
known gear) before it becomes a named reading in `extras.py`.

