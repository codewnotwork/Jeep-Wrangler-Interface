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

**Fast answers.** A scan tool waits only about 50 ms for an answer before asking
again, and a trip over USB to the PC can take longer. So the PC keeps the board loaded
with ready one-frame answers (every Mode 01 reading, the code lists 03/07/0A, the
"supported" lists) and the board answers those itself, at once. Long replies (VIN),
clearing codes (04), wake-ups and manufacturer items still go through the PC. `set`,
`raw` and `codes` update the board's table within a fraction of a second. In
`requests.csv` the note "answered by the board" marks these, and `summary.md` counts
how often the gauge asked the same thing again within 0.25 s. After updating the app,
run `Gauge Bench - copy program to board.bat` once so the board has the new program;
with the old one everything still works, only slower, and the window says so.

**Scripts.** `wrangler-obd bench --script steps.txt` runs commands from a file instead
of the keyboard, one per line, with `wait <seconds>` between them and `#` for comments.
The session ends when the script does. Handy for sweeping a reading while you watch
the gauge, for example:

```
mark sweep coolant
set coolant_temp 40
wait 10
set coolant_temp 90
wait 10
set coolant_temp 120
wait 10
```

## Screen tap (reading the gauge's LCD)

A logic analyzer on the gauge's LCD ribbon records what the gauge draws. Wiring
(2026-12-21): two 0.5 mm FPC breakouts with the LCD's ribbon in board A and a short
ribbon from the gauge's J2 into board B, joined through breadboard rows 1-10 (A pin r
in row r, B pin n in row 11-n). Analyzer: GND row 4, CH1-CH8 (sigrok D0-D7) to rows
1, 2, 5, 6, 7, 8, 9, 10, but leave CH2 off row 2 (backlight control: the analyzer
input pulls it low and the backlight goes out). Row 3 (5 V) gets nothing.

| Row | Signal |
|---|---|
| 4 | ground |
| 5 (D2) | screen 3.3 V |
| 6 (D3) | SPI data |
| 7 (D4) | SPI clock (idles low, mode 0) |
| 8 (D5) | command (low) / data (high) |
| 9 (D6) | screen reset |
| 10 (D7) | chip select, low per byte |

The screen is an ST7565-family controller. At power-up the gauge sends
`AE A3 C8 24 81 1A 2C 2E 2F 40 AF`, clears the screen and draws it whole; after that
it only sends what changes. Software: PulseView/sigrok-cli from sigrok.org, analyzer
on the WinUSB driver (Zadig).

- `wrangler-obd lcd-decode capture.sr ...` rebuilds the screen from recordings
  (oldest first) into `screen.png` and `screen.txt`, and lists every screen write.
- `Gauge Screen Watch.bat` (`wrangler-obd lcd-watch`) keeps recording 3 s at a time
  and keeps `Documents/jeep-data/lcd/screen/screen.png` current, with every write in
  `writes.log`. Start it before the gauge powers up so it catches the full screen.
