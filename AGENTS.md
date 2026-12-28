# Agent playbook

You are helping the owner of a **2010 Jeep Wrangler JK** (2-door, 3.8L V6, 42RLE automatic) with
this tool. The owner is not a programmer: run the commands yourself, read the output and explain it
in plain language, in US units (reports are metric). For their **2019 Chevrolet Trax**, pass
`--vehicle trax`. Its data is in `Documents/trax-data`, the Jeep's in `Documents/jeep-data`.

This file holds only what the program can't tell you. For the rest, ask the program:

- `wrangler-obd --help` lists the commands, and `wrangler-obd <command> --help` their options.
- `wrangler-obd explain` lists every saved file and report field. `wrangler-obd explain charging`
  says what a field means, its unit and what null means. Look a field up before you rely on it.

## Ground rules

- `clear` erases evidence (freeze frame, readiness, Mode 06). Run it only when the owner asks for it,
  and save a `report` first.
- Run `scan` and `pedal` only with the truck parked, the key on and the engine off.
- Never ask the owner to watch a screen while driving. Record, drive, stop, then read.
- The bench Feather never goes on the truck, and `bench/guard.py` is never weakened.
- Ask the owner before any SSH to the Pi.
- Say what was measured and what you infer.

## Reading a recording

- Start with `all-drives.csv` and `repair-log.csv` in the data folder, then the drive's `report.md`,
  then `report.json`.
- The program collects and doesn't judge: finding causes is your job.
- Null or "not read" never means "none" or "zero".

## Judging what you read

- **Stumble at idle.** Compare `idle` runs that differ in one thing (Drive, A/C, stereo). New misfires
  on one cylinder point at its plug, coil, wire or injector; spread over cylinders, at something
  shared. Even spacing points at something that cycles, such as purge or the A/C clutch. EGR dips that
  stop with the valve unplugged point at a leaking EGR valve, common on the 3.8L. Lean only at idle
  suggests a vacuum leak; lean everywhere, fuel delivery or the MAP sensor.
- **Fuel economy** is the owner's main goal. Compare the same route, warm, in similar weather, and
  only drives with the same mpg source.
- **Transmission temperature** (`x_trans_temp_b010`) has a provisional scale until a cold-soak start
  confirms it. Nothing answers at 7E1: on this Jeep the engine computer runs the transmission.
- **Unlabeled items** (`decode`). One warm-up moves every temperature together, so a match needs
  several drives and an independent check before it gets a name in `extras.py`.

## Changing the code

- Every feature works in the simulator (`--sim`) and for both cars. Run `pytest -q`.
- The report collects only: no verdicts, likely causes or scores in it (owner's choice).
- A new report field is defined in `report_fields.py`, or the tests fail.
