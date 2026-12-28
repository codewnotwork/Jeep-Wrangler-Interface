# Jeep Wrangler Interface

OBD-II monitoring and diagnostics for a **2010 Jeep Wrangler JK (2-door, 3.8L V6)**
through an ELM327-compatible adapter.

## Hardware

Any ELM327-compatible adapter works: USB, Bluetooth (serial), or Wi-Fi. A genuine
or OBDLink-class adapter is more reliable than cheap clones. The 2010 JK's PCM speaks
ISO 15765-4 CAN (11-bit, 500 kbaud), which the tool detects automatically.

The OBD port is under the dash, left of the steering column.

## The easy way: the app

Double-click **`Wrangler Diagnostics.pyw`** in this folder. It opens in your web browser.
No typing needed. If Windows asks which program to open the `.pyw` file with, double-click
`Wrangler Diagnostics.bat` instead. To put it on the desktop, right-click the `.pyw` file
and choose Send to > Desktop (create shortcut). If the app fails to start, the `.pyw` shows
the error in a pop-up and saves it to `Documents\jeep-data\last-error.txt`. The `.bat` runs
the app in a window that stays open, so any error stays on screen.

Press **Connect**, then use the **Dashboard** tab:

- **Start monitoring** records every reading the truck answers (all supported standard
  readings plus the Chrysler extras such as transmission temperature, when the truck
  reports them) until you press **Stop and save**.
- **Tiles**: pick a reading from the list and press Add tile. Each tile shows the current
  value, the low and high, and a trend line. Drag tiles to rearrange them, press the x to
  remove one. Your layout is remembered. The window selector sets how far back the trend
  lines go (1 to 60 minutes).
- **Markers**: type what you just changed ("A/C on", "cleaned throttle body") and press
  Add marker. It shows as a line on every trend and the saved report compares the
  readings before and after it.
- **Trouble codes during this recording**: the check engine light, the stored code count
  and the pending codes are read every 30 seconds; any change is saved at once with every
  code and the freeze frame. The app collects and tidies data only: it does not judge what
  the readings mean. That is left to whoever reads the report (an AI model or a mechanic).
- **Notes** (optional): anything worth knowing about the recording, such as "stereo on" or "A/C on".
  You can edit it while recording; it is saved with the report when you press Stop and save.
- **Tire size**: both boxes match by default (no correction). Change them only if the tires are
  clearly a different size from what the truck is set up for; speed, distance and mpg are then
  corrected for the difference.
- **Battery check**: press Start monitoring with the key on and the engine off, then start the
  engine. The app watches the voltage while it cranks and saves the resting voltage and the lowest
  point.
- **Drive history** (bottom of the Dashboard): one point per saved recording, so the same commute
  can be compared over weeks: mpg, warm-up time and the share of fuel burned warming
  up, long-term fuel correction at idle and at cruise, idle steadiness, resting and cranking
  voltage, and charging (seconds until charging, running average and lowest, time below 13 V).
  The mpg comes from the fuel the engine computer reports, uncorrected; drives without that
  reading show an air flow estimate, marked as one. The table under the charts has a notes box for
  every drive (saved as `drive-notes.txt` in its folder), and below it is the **Repair log**: date,
  odometer and what was done, kept in `repair-log.csv`. The same numbers for every drive are in
  `all-drives.csv`, made again each time a drive arrives or the app opens.
- **Stop and save** writes a folder under `Documents\jeep-data` holding `report.md` and
  `report.json` (written for an AI model or a mechanic to read: codes, readiness and on-board
  test results, statistics for every reading, code checks, before/after each marker), `log.csv` (every sample) and
  `markers.json`.

**Updates** happen by themselves: each time you open the app with an internet connection, it
checks GitHub for a newer version and installs it before the window opens (your recordings and
settings are not touched). The drive receiver also checks once a day in the background
([details](docs/raspberry-pi.md#day-to-day)). Offline, it starts as usual. You can turn this off, or check by hand,
under "App version" on the Dashboard tab. This needs the GitHub repository to be public.

The **Guided steps** tab keeps the one-button procedures (pedal map, record a drive, idle
checks, transmission temperature scan, make a ZIP to send).

The app runs only on this computer (it is a small local web server, nothing is sent
anywhere) and closes by itself a couple of minutes after its browser tab is closed. The
first time, run `pip install -e .` in this folder once so `pyserial` is installed.

## Second vehicle: 2019 Chevy Trax

The same app also works on a **2019 Chevrolet Trax** (1.4L turbo, 6-speed automatic, AWD).
Double-click **`Trax Diagnostics.pyw`** (or `Trax Diagnostics.bat` to see errors) instead
of the Wrangler launcher. It is the same app with the Trax profile, so:

- recordings, settings, dashboard layout and progress go in `Documents\trax-data`, kept
  apart from the Jeep's `Documents\jeep-data`;
- reports name the Trax, and the transmission computer is asked for at **7E2** (GM's
  usual address) instead of the Jeep's 7E1;
- the manufacturer readings tried are the Trax list in `extras.py`: transmission fluid
  temperature (`22 1940` on 7E2), current gear, input shaft speed, converter slip, boost,
  total knock retard, misfire counts, oil temperature and pressure, A/C pressure and the four
  tire pressures (asked of the tire module at 241, which answers on 641). From the
  [OBDb Chevrolet-Trax set](https://github.com/OBDb/Chevrolet-Trax) (CC BY-SA 4.0); **none
  confirmed on the car yet**;
- its logger tab is **In-Trax logger**, for a second Pi that rides in the Trax. Both Pis send to
  the same PC: one drive receiver serves both cars and tells them apart by the pairing code each
  Pi was given at Install on Pi. Trax drives arrive in `Documents\trax-data` as `... trax drive`.
  Both apps can be open at once, each showing its own car. Setup:
  [docs/raspberry-pi.md](docs/raspberry-pi.md#a-second-pi-in-the-trax).

On the command line, add `--vehicle trax` (for example
`python -m wrangler_obd --port COM3 --vehicle trax report --out reports/trax-baseline`).
On a Pi logger, `"vehicle": "trax"` in its config does the same (Install on Pi writes it). Profiles live in
`vehicles.py`; the Jeep is the default everywhere, so nothing changes for the Jeep.

## One codebase, two cars: who does what

Both cars run this one program. What differs between them is data, kept in a profile per vehicle
(`vehicles.py`, and each car's readings in `extras.py`): module addresses, readings, tire size,
data folder and Pi name.

- **The Wrangler Interface project owns this code, for both cars.** Its Development thread is the
  only place changes are written, always as a pull request to `main`.
- **The Trax project handles the Trax's data and diagnostics**: its drives, its findings and which
  readings its car really answers. It doesn't write code here. Feature ideas, bugs and confirmed
  readings go to the Wrangler Interface project, which builds them.
- **No forks and no second copy.** Something new goes in the shared code when both cars can use it,
  and in a profile, as a reading or a switch, when only one can.
- **Each car's data stays separate**: its own app window, data folder and pairing code. The two Pis
  share only the drive receiver on the PC.
- **Every change has to work for both profiles.** The tests cover both, including two Pis sending to
  one receiver, and must pass before a merge. Both Pis update from the same copy on the PC.

## In-Jeep logger (Raspberry Pi)

A Raspberry Pi (4 Model B 1 GB, 3, Zero 2 W or Zero W) with a LiFePO4wered/Pi+ power board can live in the Jeep,
record every drive by itself and send it to the PC over home WiFi. The app's
**In-Jeep logger** tab installs it on the Pi with one button and lists the drives
that arrive. Shopping list and setup steps: [docs/raspberry-pi.md](docs/raspberry-pi.md).
On every drive it also reads a few of the engine computer's 1,800 unlabeled items, and
the tab's **Hidden engine data** card says which ones follow rpm, speed, a temperature or
the gear (`decoder.py`).

## Gauge test bench

A desk "fake Jeep" for working out what an OBD gauge does: an Adafruit CAN Feather answers the gauge as the engine computer and every request is logged. Bench only, never on the truck. See [docs/bench.md](docs/bench.md).

## Install

```bash
pip install -e .            # or: pip install -e .[dev] for tests
```

Requires Python 3.10+ and `pyserial`. The serial baud rate is auto-detected; pass `--baud` to force one.

## Usage

Pick the adapter with `--port` (USB/Bluetooth), `--tcp` (Wi-Fi), or `--sim` (built-in
simulator, no truck needed).

```bash
wrangler-obd --sim info                       # adapter, protocol, VIN, battery, CEL
wrangler-obd --port COM3 --search-protocol info  # let the adapter find the CAN setting itself
wrangler-obd --port /dev/ttyUSB0 pids         # PIDs your PCM supports
wrangler-obd --tcp 192.168.0.10:35000 live    # live terminal dashboard
wrangler-obd --port COM3 live --pids rpm,coolant_temp,ltft_b1,ltft_b2
wrangler-obd --port /dev/rfcomm0 dtc          # stored, pending, permanent codes
wrangler-obd --port /dev/ttyUSB0 clear        # clear codes (engine off, key on); save a report first, this erases the evidence
wrangler-obd --port /dev/ttyUSB0 log --out drive.csv --duration 600
wrangler-obd --port COM3 freeze               # sensor values saved when a code set
wrangler-obd --port COM3 readiness            # emissions monitors complete or not
wrangler-obd --port COM3 tests                # Mode 06: misfire counts, catalyst, O2, EVAP
wrangler-obd --port COM3 report --out jeep-report --duration 300 --notes "rough idle when cold"
```

Values display in US units by default; add `--metric` for °C, km/h and kPa.
CSV logs are always in metric (SAE native units) so they're unambiguous.

### Live PIDs

| key | description |
|---|---|
| `rpm`, `speed`, `engine_load`, `throttle`, `map`, `maf` | engine and airflow |
| `coolant_temp`, `intake_temp`, `ambient_temp` | temperatures |
| `stft_b1`, `ltft_b1`, `stft_b2`, `ltft_b2` | fuel trims, both banks |
| `o2_b1s1`, `o2_b1s2`, `o2_b2s1`, `o2_b2s2` | O2 sensor voltages |
| `timing_advance`, `module_voltage`, `fuel_level`, `baro`, `run_time` | misc |

### Diagnostic report (for you or an LLM)

`report` writes a folder with three files:

- `report.md`: a readable summary you can paste or upload into a chat with an LLM. It
  opens with a short prompt, then trouble codes, freeze frame, readiness
  monitors, Mode 06 test results and a snapshot of every reading.
- `report.json`: the same data in a stable structure (`"schema": "wrangler-obd-report/1"`).
- `log.csv`: the raw recording, only when `--duration` is given.

With `--duration`, the summary also includes statistics split into warm idle and warm
cruise and how actively the upstream O2 sensors switch.
For the most useful report, start with a warm engine, let it idle for a minute, then
drive at a steady speed for a few minutes. Report numbers are always metric.


### Fuel economy

Any `report` run with `--duration` includes an estimated mpg for the drive, split by speed
(stopped, under 30, 30 to 55, over 55 mph) with the share of fuel burned in each.

```bash
wrangler-obd --port COM3 report --out commute --duration 1800 --speed-factor 1.03
```

Drives recorded by the app or the Pi add up the fuel mass the engine computer reports per
injection, as it is, with no correction. This command doesn't read that item, so it estimates fuel
use from manifold pressure, RPM and intake temperature (the 3.8L has no air flow sensor): fine for
comparing its own runs, approximate as an absolute number.

If the tires are a different size than the computer is set up for, the reported speed and
distance are off. Hold a steady 60 mph on the speedometer, read a
phone GPS, and pass `--speed-factor` as GPS speed divided by 60. Or pass
`--tire 33 --tire-calibrated 32` with both diameters in inches.

### Idle check

```bash
wrangler-obd --port COM3 idle --out idle-baseline --notes "Park, A/C off, stereo off"
```

For a stumble at idle that is too small to see on the tach. It samples RPM, short term
fuel trims, upstream O2 sensors, manifold pressure, spark timing and voltage several
times a second for three minutes, along with commanded EVAP purge and EGR, then reports each RPM dip with what the other readings
did at that moment, whether the dips come at a regular rhythm, and how many new misfires
the PCM counted per cylinder during the run. Output is `idle-report.md`,
`idle-report.json` and `idle-log.csv`.

Run it once as a baseline (fully warm, Park, everything off), then again while changing
one thing at a time (in Drive with the brake held, A/C on, stereo on) and compare.
A very brief dip can fall between samples, so the PCM's misfire counters are the more
reliable evidence when the two disagree.

### Transmission temperature and other manufacturer readings

Every `report` also tries a short list of Chrysler-specific requests and includes any the
truck answers under "Manufacturer readings": transmission fluid temperature (on this Jeep the
engine computer has it, item `22 B010`, found 12/10/2026), engine oil temperature and pressure, knock sensors, injector pulse widths (raw
counts: the published scale doesn't fit this engine), fuel mass and required fuel per
cylinder, the odometer, torque converter slip, and finer manifold and barometric pressure.
The identifiers come from the community OBDb signal sets
[Jeep-Wrangler-JK](https://github.com/OBDb/Jeep-Wrangler-JK) and
[Jeep-Wrangler](https://github.com/OBDb/Jeep-Wrangler) (CC BY-SA 4.0). Each reading sets how
often a drive reads it: fuel mass for cylinder 1 on every pass (recorded drives
add up their mpg from it), the odometer rarely. Those sets span many engines and years and their test data shows a
2010 truck rejecting some of them, so each is marked unconfirmed until checked on this
truck. The list is in `extras.py`.

The scale of the transmission temperature is provisional until a start after a cold soak confirms
it. No separate transmission computer answers on this Jeep.

To look for a reading that isn't in the list yet, `scan` asks the engine computer for a whole range of
items (read-only; `--service 22` covers the large range and can take an hour):

```bash
wrangler-obd --port COM3 scan --module engine --out cold.json --label "cold, sat overnight"
# drive 30 minutes, park, key on, engine off
wrangler-obd --port COM3 scan --module engine --out hot.json --label "hot" --compare cold.json
```

The second run prints the items that changed. The one that went from about ambient to
operating temperature is a temperature; which one takes more than one drive to tell. Run scans parked, key on, engine off.

### Pedal map

```bash
wrangler-obd --port COM3 pedal --out pedal-stock --notes stock
```

Records how far the PCM opens the throttle for each pedal position (key on, engine off,
press the pedal slowly to the floor and release). Useful as a stock baseline to compare
against a throttle controller or a tune.

### Using an AI agent

`AGENTS.md` is what Claude Code, Codex or a similar agent reads first: only the rules the program can't enforce
itself, kept short because it is read on every task. What a report's fields and files mean comes from the program itself:

```bash
wrangler-obd explain                    # every file and top-level field
wrangler-obd explain charging           # one field, and everything inside it
```

### Windows setup

1. Install Python 3.10 or newer from python.org and tick "Add python.exe to PATH".
2. Plug in the OBDLink EX. Windows should install its driver and give it a COM port.
3. In the project folder run `pip install -e .`, then `wrangler-obd ports` to find the
   COM port, then `wrangler-obd --port COM3 info` (with your port) with the key on.

## Library use

```python
from wrangler_obd import Elm327, SerialTransport

elm = Elm327(SerialTransport("/dev/ttyUSB0"))
elm.connect()
print(elm.read_pid("rpm").value)
print(elm.read_dtcs())
```

## Layout

- `transport.py`: serial and TCP byte transports
- `elm327.py`: adapter setup, response parsing (incl. multi-frame CAN), Mode 01/02/03/04/06/07/09/0A
- `pids.py`: PID definitions, decoders, unit conversion
- `dtc.py`: trouble code decoding and descriptions (generic + common JK codes)
- `mode06.py`: on-board test result decoding (monitor names, unit scaling)
- `idle.py`: idle check (RPM dip detection, misfire counter change)
- `economy.py`: fuel use and mpg from the PCM's fuel mass, or estimated from MAP, RPM and intake temperature
- `logbook.py`: `all-drives.csv`, the repair log and the notes on drives
- `drives.py`: one summary line per drive (mpg, warm-up, fuel corrections) and the drive history
- `battery.py`: resting, cranking and charging voltage numbers, and key ons without a start
- `autoupdate.py`: the receiver's daily background update, with a way back if the new version won't run
- `vehicles.py`: vehicle profiles (Jeep, Trax): report name, data folder, CAN setting, module addresses
- `extras.py`: manufacturer readings to try, one list per vehicle (Jeep list from the OBDb signal set)
- `scan.py`: finds manufacturer data items (services 21 and 22) on one module
- `pedal.py`: pedal-to-throttle curve
- `app.py`, `app.html`: the point-and-click app (local web page)
- `updater.py`: checks GitHub for a newer version at launch and installs it
- `monitor.py`: background recorder behind the dashboard (all readings, markers, saved report)
- `troubleshoot.py`: idle/cruise segment finders used by the report (its fault-pattern rules are no longer used)
- `alerts.py`: temperature-dependent voltage limits used by the segment math (its warnings are no longer shown)
- `report.py`: diagnostic report (JSON + Markdown) and log statistics
- `report_fields.py`: what every field in the saved reports means (`wrangler-obd explain`); the tests hold the reports to it
- `checks.py`: per-drive numbers: fuel trims by bank, coast-down, transmission temperature
- `simulator.py`: fake ELM327 + JK PCM that speaks the real text protocol
- `logger.py`, `cli.py`: CSV logging and the `wrangler-obd` command
- `carlogger.py`: the in-Jeep logger that runs on the Raspberry Pi
- `live.py`: read-only questions to the car through the Pi, parked or during a drive
- `survey.py`: maps which modules and data items the car answers
- `piupdate.py`: the Pi updating its own logger from the PC
- `durable.py`: writing files so that a power cut can't leave them empty or half written
- `itemwatch.py`: on the Pi, reads a few of the engine computer's unlabeled items on every pass (`items.csv`)
- `pidsearch.py`: on the Trax's Pi, asks the car for every published PID, a few per pass, and lists which ones answer (`pid-search.md`)
- `pidlist_trax.py`: those PIDs, with where each is listed
- `decoder.py`: on the PC, matches those items against the known readings (`wrangler-obd decode`)
- `health.py`: how the Pi itself did during a drive (`pi-health.jsonl`)
- `journal.py`: every request to the adapter and its reply as they were, per drive (`journal.jsonl.gz`)
- `recorder.py`: on the Pi, one list of questions for the car, each at its own pace by what the engine is doing, asked read-only; it keeps the journal and nothing else (setting `"recorder": "new"`; the logger in `monitor.py` records instead when the recorder fails twice, and on a car whose file does not allow it)
- `desk/`: on the PC, a drive's `log.csv` and report built from its journal (`wrangler-obd from-journal <drive-folder>`); the receiver does this when a recorder's drive arrives
- `cars/`: one data file per car (`jeep.json`, `trax.json`): modules, addresses and manufacturer readings with their formulas, read by `desk/` and `recorder.py`
- `sync.py`, `receiver.py`: sending drives from the Pi, and the receiver on the PC
- `pisetup.py`, `pi/`: installing the logger on the Pi from the app

## Roadmap

1. **Core** (this release): driver, live PIDs, DTCs, logging, CLI, simulator
2. **Dashboard**: local web UI with gauges, charts and a DTC panel
3. **Diagnostics**: freeze frame, readiness monitors, alerts (overheat, low voltage, trims)
4. **JK extras**: Chrysler Mode 22 PIDs such as transmission temperature
