"""The screen tap decoder: SPI bytes out of a recording, then the picture."""

from pathlib import Path

from wrangler_obd.bench import lcd
from wrangler_obd.cli import main

CLK, DAT, CS, DC = 4, 3, 7, 5
IDLE = (1 << CS) | (1 << 0) | (1 << 2) | (1 << 6)   # select high, the steady-high lines


def spi(stream, cs_glitch_after=None):
    """Samples for a list of (is_command, byte): 3 samples per half clock, CS low per byte."""
    out = bytearray([IDLE] * 20)
    for n, (cmd, value) in enumerate(stream):
        base = IDLE & ~(1 << CS)
        if not cmd:
            base |= 1 << DC
        for bit in range(8):
            level = (value >> (7 - bit)) & 1
            s = base | (level << DAT)
            out += bytes([s] * 3) + bytes([s | (1 << CLK)] * 3)
            if cs_glitch_after == (n, bit):
                out += bytes([IDLE] * 4)        # chip select drops mid-byte
        out += bytes([base] * 2) + bytes([IDLE] * 6)
    return bytes(out)


STAR = [0x00, 0x28, 0x10, 0x7C, 0x10, 0x28]


def test_decodes_bytes_and_draws_where_the_gauge_says(tmp_path):
    stream = [(True, c) for c in (0xAE, 0xA3, 0xC8, 0xAF, 0xB4, 0x02, 0x11)] + [(False, b) for b in STAR]
    rec = lcd.Recording(12e6, spi(stream))
    data = lcd.spi_bytes(rec)
    assert [(b.command, b.value) for b in data] == stream
    screen = lcd.Screen()
    screen.feed(data)
    assert screen.on and bytes(screen.ram[4][18:24]) == bytes(STAR)
    assert screen.writes[0][1:] == (4, 18, bytes(STAR))
    # the star's middle column (0x7C = rows 2-6 of page 4) is drawn
    assert [screen.pixel(21, 32 + r) for r in range(8)] == [False, False, True, True, True, True, True, False]
    txt = screen.text().splitlines()
    assert len(txt) == 64 and txt[34][18:24] == "...#.."


def test_round_trip_through_an_sr_file_and_the_command_line(tmp_path):
    stream = [(True, 0xB0), (True, 0x00), (True, 0x10)] + [(False, 0xFF)] * 4
    f = tmp_path / "cap.sr"
    lcd.write_sr(f, lcd.Recording(12e6, spi(stream)))
    rec = lcd.read_sr(f)
    assert rec.samplerate == 12e6
    out = tmp_path / "screen"
    assert main(["lcd-decode", str(f), "--out", str(out)]) == 0
    png = (out / "screen.png").read_bytes()
    assert png.startswith(b"\x89PNG")
    lines = (out / "screen.txt").read_text().splitlines()
    assert lines[0].startswith("####.") and lines[8].startswith(".....")


def test_half_bytes_and_data_with_no_known_position_are_dropped():
    stream = [(False, 0x55), (True, 0xB1), (True, 0x05), (True, 0x10), (False, 0xAA), (False, 0x0F)]
    rec = lcd.Recording(12e6, spi(stream, cs_glitch_after=(4, 3)))
    data = lcd.spi_bytes(rec)
    # the glitched byte is lost, the rest stays in step
    assert [(b.command, b.value) for b in data] == [(False, 0x55), (True, 0xB1), (True, 0x05), (True, 0x10), (False, 0x0F)]
    screen = lcd.Screen()
    screen.lost_track()
    screen.feed(data)
    # 0x55 came before any position, so it's not drawn anywhere
    assert all(v == 0 for v in screen.ram[0]) and screen.ram[1][5] == 0x0F


def test_screen_is_kept_across_recordings():
    screen = lcd.Screen()
    screen.feed(lcd.spi_bytes(lcd.Recording(12e6, spi([(True, 0xB2), (True, 0x00), (True, 0x10), (False, 0x81)]))))
    screen.lost_track()
    screen.feed(lcd.spi_bytes(lcd.Recording(12e6, spi([(True, 0xB3), (True, 0x01), (True, 0x10), (False, 0x18)]))), t0=5.0)
    assert screen.ram[2][0] == 0x81 and screen.ram[3][1] == 0x18
    assert screen.writes[-1][0] >= 5.0
    assert len(lcd.describe(screen)) == 2
