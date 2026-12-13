# Wrangler bench firmware for the Adafruit RP2040 CAN Bus Feather (CircuitPython).
#
# The board is a dumb bridge between the CAN bus and the PC: it reports every
# frame it hears, and sends the reply frames the PC asks for. All the "engine
# computer" logic lives in the PC program (wrangler-obd bench).
#
# Safety (see guard.py): it starts listen-only and only starts answering when
# the bench looks like a bench (a gauge asking, nobody answering, no other
# traffic). It only ever sends on reply addresses 7E8-7EF, and goes back to
# listen-only the moment another computer answers or the PC goes quiet.
#
# Lines to the PC (second USB serial port):
#   HELLO wrangler-bench <version>
#   R <seconds> <id hex, x prefix if 29-bit> <data hex>     a frame heard
#   STATE <listening|armed|tripped> <reason>
#   OK <what> / REFUSED <why>
# Lines from the PC:
#   PING, ARM, SAFE, T <id hex> <data hex>

import time

import board
import usb_cdc
from binascii import hexlify, unhexlify
from digitalio import DigitalInOut

from adafruit_mcp2515 import MCP2515
from adafruit_mcp2515.canio import Message

import guard as G

VERSION = "1"
BAUD = 500000  # the 2010 JK's diagnostic bus: 11-bit CAN at 500 kbaud

ser = usb_cdc.data
cs = DigitalInOut(board.CAN_CS)
cs.switch_to_output()
spi = board.SPI()

try:
    import neopixel
    pixel = neopixel.NeoPixel(board.NEOPIXEL, 1, brightness=0.1)
except Exception:  # the light is only a nicety
    pixel = None

COLORS = {G.LISTENING: (0, 0, 255), G.ARMED: (0, 255, 0), G.TRIPPED: (255, 0, 0)}


def say(line):
    if ser is not None:
        ser.write((line + "\n").encode())


def open_bus(silent):
    bus = MCP2515(spi, cs, baudrate=BAUD, silent=silent)
    return bus, bus.listen(timeout=0)


def show(g):
    if pixel is not None:
        pixel[0] = COLORS.get(g.state, (255, 255, 255))
    say("STATE " + g.state + " " + g.reason)


bus, listener = open_bus(True)
g = G.Guard(time.monotonic())
say("HELLO wrangler-bench " + VERSION)
show(g)
pending = b""


def go_silent(why):
    global bus, listener
    bus, listener = open_bus(True)
    if why:
        g.reason = why
    show(g)


def handle(line, now):
    global bus, listener
    parts = line.split()
    if not parts:
        return
    cmd = parts[0].upper()
    g.checkin(now)
    if cmd == "PING":
        say("PONG wrangler-bench " + VERSION + " " + g.state)
    elif cmd == "ARM":
        why = g.why_not(now)
        if why:
            say("REFUSED " + why)
        elif g.state != G.ARMED:
            g.arm(now)
            bus, listener = open_bus(False)
            say("OK armed")
            show(g)
        else:
            say("OK armed")
    elif cmd == "SAFE":
        g.disarm(now)
        go_silent("asked by the PC")
        say("OK safe")
    elif cmd == "T":
        if len(parts) != 3:
            say("REFUSED usage: T <id> <data>")
            return
        can_id = int(parts[1], 16)
        data = unhexlify(parts[2])
        if g.state != G.ARMED:
            say("REFUSED not armed")
        elif not G.may_send(can_id) or len(data) > 8:
            say("REFUSED the bench only sends replies on 7E8-7EF")
        else:
            try:
                bus.send(Message(id=can_id, data=data, extended=False))
            except RuntimeError as exc:
                say("REFUSED send failed: " + str(exc))
    else:
        say("REFUSED unknown command " + cmd)


while True:
    now = time.monotonic()
    for _ in range(listener.in_waiting()):
        msg = listener.receive()
        if msg is None:
            break
        ext = bool(getattr(msg, "extended", False))
        data = getattr(msg, "data", b"") or b""
        say("R %.4f %s%X %s" % (now, "x" if ext else "", msg.id, hexlify(data).decode()))
        if g.heard(msg.id, ext, now):
            go_silent("")
            say("REFUSED tripped: " + g.reason)
    if g.check_quiet(now):
        go_silent("the PC stopped checking in")
    if ser is not None and ser.in_waiting:
        pending += ser.read(ser.in_waiting)
        while b"\n" in pending:
            raw, pending = pending.split(b"\n", 1)
            try:
                handle(raw.decode().strip(), now)
            except Exception as exc:  # a bad line must never stop the bridge
                say("REFUSED " + str(exc))
