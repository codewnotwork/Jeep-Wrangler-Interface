"""A desk "fake Jeep" for working out what an OBD gauge does.

The UltraGauge plugs into a female OBD socket on the bench. An Adafruit RP2040
CAN Bus Feather on the same two CAN wires runs ``feather/code.py`` and passes
frames to and from the PC, where ``ecu.FakeEcu`` answers as the Jeep's engine
computer and ``runner.Bench`` logs every request the gauge makes.

Never on the truck: the Feather refuses to answer when anything else on the
bus answers (see ``guard.py``), and the PC program refuses to run on the
Raspberry Pi in the Jeep.
"""
