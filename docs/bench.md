# Gauge test bench ("fake Jeep")

A desk setup for working out what an OBD gauge (the UltraGauge EM Plus) does, by
watching what it asks for and what it shows for answers we control. Nothing is read
out of the gauge itself.

**Bench only.** The bench board pretends to be the engine computer. It must never be
plugged into the truck. It protects itself anyway: it starts out only listening (it acknowledges frames but sends no messages), refuses to
answer if anything else on the bus answers or talks, trips (and stays off until its
reset button is pressed) the moment another computer replies, only ever transmits on
the reply addresses 7E8-7EF, and goes quiet if the PC program stops. The PC program
refuses to run on the Raspberry Pi.

## Parts

- Adafruit RP2040 CAN Bus Feather (#5724): the "engine computer". Has a 120 ohm
  terminating resistor on board.
- Female OBD-II socket with leads (J1962F pigtail): the gauge plugs into this.
- 12 V supply (5.5 x 2.1 mm, center positive), in-line switch (#1125), breadboard
  barrel jack (#373), breadboard, jumper wires.
- Two 220 ohm resistors side by side (about 110 ohm): the terminator at the gauge end.

## Wiring

| From | To |
|---|---|
| 12 V supply | in-line switch, then the breadboard barrel jack |
| Barrel jack + (center) | breadboard red rail |
| Barrel jack - | breadboard blue rail |
| OBD socket pin 16 (battery +) | red rail |
| OBD socket pins 4 and 5 (grounds) | blue rail |
| OBD socket pin 6 (CAN high) | Feather terminal **H** |
| OBD socket pin 14 (CAN low) | Feather terminal **L** |
| Feather terminal middle (GND) | blue rail |
| Two 220 ohm resistors, side by side | between pin 6 and pin 14 rows |
| Feather USB-C | the desktop PC |

Check the barrel jack's polarity and each pigtail wire's pin with a meter before
switching on: the lead colors are not standard. The gauge gets its power from pin 16,
so nothing else powers it.

## Setting up the Feather (once)

1. Download CircuitPython for "Adafruit RP2040 CAN Bus Feather" from circuitpython.org
   (the .UF2 file).
2. Plug the Feather into the PC, hold BOOT and press RESET (or double-press RESET).
   A drive called RPI-RP2 appears. Drag the .UF2 onto it. It restarts as CIRCUITPY.
3. Double-click `Gauge Bench - copy program to board.bat` (or run
   `wrangler-obd bench-files`). It copies `code.py`, `boot.py`, `guard.py` and the two
   libraries the board needs (`lib/adafruit_mcp2515`, `lib/adafruit_bus_device`). No
   download from Adafruit is needed.
4. If Windows asks whether to replace files on CIRCUITPY, say yes.
5. Press RESET once. The light on the board turns blue: listening.

Light colors: blue = listening, green = answering as the engine computer, red =
tripped (something else answered; press RESET).

## A session

1. Gauge plugged into the bench socket, switch off.
2. Double-click `Gauge Bench.bat` (or run `wrangler-obd bench`).
3. Switch the 12 V on. Within a few seconds the window says the board is armed and
   the gauge starts getting answers.
4. Type commands while it runs: `show`, `set rpm 2500`, `set coolant_temp 95`,
   `raw 22 B010 2400`, `codes P0456`, `mark pressed the left button`, `stats`, `help`.
5. Type `quit`. The session is saved in `Documents/jeep-data/bench-<date>/`:
   `requests.csv` (every request and reply, with times) and `summary.md` /
   `summary.json` (each kind of request, how often, and the start-up order).

The bench starts at a warm idle based on the truck's real answers (the same 41
standard readings, no MAF sensor). Manufacturer items (service 22, such as B010) only
answer after a `3E 01` wake-up, the same as the truck.
