# Agent playbook

A tool for the owner's 2010 Jeep Wrangler JK and, with `--vehicle trax`, their 2019 Chevrolet Trax.
Ask the program about itself: `wrangler-obd --help` for the commands, `wrangler-obd explain` for every
saved file and report field.

## Rules the program can't enforce

- Never ask the owner to watch a screen while driving. Record, drive, stop, then read.
- Run `scan` and `pedal` only with the truck parked, the key on and the engine off.
- The bench Feather never goes on the truck, and `bench/guard.py` is never weakened.
- Ask the owner before any SSH to the Pi.
- The report collects only: no verdicts, likely causes or scores in it (owner's choice).
