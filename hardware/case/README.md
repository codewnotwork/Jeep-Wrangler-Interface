# In-Jeep logger case

A two-piece 3D-printable case for the in-Jeep OBD logger:
Raspberry Pi 4 Model B + Silicognition LiFePO4wered/Pi+ (18650 cell) on top,
with the OBDLink EX plugged into one of the Pi's USB-A ports.

| File | What it is |
|---|---|
| `base.stl` | Tub that holds the Pi. Prints upright on its flat bottom, no supports. |
| `lid.stl` | Vented lid. Already exported top-face down (lip pointing up), so it drops straight onto the plate. No supports. |
| `wrangler-logger-case.scad` | OpenSCAD source. Every size is a named setting at the top. |
| `preview-*.png` | Renders of the assembly, the underside and the print layout. |

Outside size: about 94 x 102 x 37 mm with the lid on (126 mm long including the mounting flanges).

The power-board sizes were measured with calipers on the real
LiFePO4wered/Pi+ (December 2026), so the board's overhang at the SD end, the
18650 holder and the GPIO pins that poke up through the board all have room.

## Material (Bambu A1)

Print it in **PETG** (for example Bambu PETG HF, using the printer's
built-in PETG profile). The A1 prints PETG well without an enclosure.

PLA is fine for a quick **test-fit print**, but not for the one that lives
in the Jeep. A closed Jeep in summer gets hot enough under the dash to soften
PLA (around 55-60 °C). The zip ties keep pulling on the case and the
standoffs carry the Pi, so PLA would slowly sag and loosen. ASA holds up even
better, but it warps on an open-frame printer like the A1, so PETG is the
right choice there.

Slicer: 0.2 mm layers, 3 walls, 20 % gyroid infill, no supports.
The base prints upright on its flat bottom; the only bridges are the two
6 mm strap grooves underneath and the small tops of the openings. The lid
STL is already flipped so its top face is on the plate.

## Hardware

* 2 screws for the two Pi holes on the side away from the GPIO header. The
  standoff holes are 3.3 mm (`pi_screw_hole`), enlarged 50% after the first
  test print. That is wider than an M2.5 screw, so an M2.5 will not thread
  into it; the Pi then rests on these two standoffs and is held by the two
  power-board screws. For screws that bite, set `pi_screw_hole` to about
  2.4 mm (M2.5 self-tapping) and re-export.
* The two holes next to the GPIO header already carry the power board's own
  M2.5 screws and nuts. Those nuts drop into the hex pockets on top of the
  two wider standoffs, so no extra screws there.
* 4 x M3 x 8 mm self-tapping screws to hold the lid on (through the four ears).
* Mounting: the two end flanges take #8 / M4 screws (or zip ties). Screwing
  at least one flange to a dash bracket or other metal is the most solid
  option. Two 6 mm grooves across the bottom keep zip ties (up to 5 mm wide)
  from sliding when you strap the case to a bracket or a harness bundle.
  For a plain flat bottom for Velcro, set `tie_grooves = false` and re-export.
* Cable tie-downs: each flange has a pair of small slots right beside the
  wall. Run a small zip tie down through one, around the cable, and up
  through the other, so vibration doesn't work the plug loose. The USB-end
  pair lines up with the upper (blue) USB 3 port, so plug the OBDLink EX
  in there; the SD-end pair lines up with the power board's micro-USB input.

## Heat sinks

The power board sits about 9-10 mm above the Pi's CPU and RAM. Put the
**short** heat sinks (6 mm tall or less) on the CPU and RAM, which sit under
the power board. The USB controller chip near the USB ports has open space
above it, so any heat sink fits there.

## Assembly

1. Stack the power board on the Pi with its screws, spacers and nuts as its
   instructions say. Fit the heat sinks first.
2. Take the microSD card out.
3. Tilt the stack and slide the USB/Ethernet ports into their openings
   first (the openings have a solid bar over the top), then let the SD end
   down onto the standoffs. The nuts under the Pi drop into the two hex
   pockets.
4. Put the two short screws into the other two standoffs. Refit the SD card
   through the slot at the end.
5. Plug the car charger cable into the power board's micro-USB input through
   the opening at the SD end (the board's button is reachable through the
   same opening), plug the OBDLink EX into the upper blue USB port,
   tie both cables down at the flanges, and screw the lid on.

## Power cable

The board in this Jeep has a **Micro-USB** power input, so a short
**USB-A to Micro-USB** cord from the car charger is the right cable. (Some
later revisions of the LiFePO4wered/Pi+ use USB Type-C instead.) Plug it
into the power board, not the Pi's own USB-C port.

## Where to put it

The power board is rated for 0 to 50 °C (32 to 122 °F). Keep the case out of
direct sun and well away from the floor heater outlet, and pick a spot that
cabin heat reaches soon after start-up, since the cell charges while you
drive. A LiFePO4 cell is the safest lithium chemistry, but charging it below
freezing wears it faster.

## Changing things

Open `wrangler-logger-case.scad` in OpenSCAD (free, openscad.org), change a
setting at the top, then press F6 and File > Export > STL. Or from a
command line:

```
openscad -D 'part="base"' -o base.stl wrangler-logger-case.scad
openscad -D 'part="lid"'  -o lid.stl  wrangler-logger-case.scad
```

Useful settings: `fit` (lid looseness), `standoff_h`, `headroom`,
`flange_len` / `slot_d` (mounting), `tie_grooves`, `cable_y_sd` /
`cable_y_usb` (cable tie-downs), and `pp_win_y0` / `pp_win_y1` /
`pp_win_z0` / `pp_win_z1` (micro-USB and button opening), and
`pi_screw_hole` / `pp_screw_hole` (standoff holes).
