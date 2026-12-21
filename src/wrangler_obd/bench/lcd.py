"""Read the gauge's screen from its LCD ribbon (the "screen tap").

A logic analyzer on the ribbon between the gauge's main board and its LCD records
the SPI traffic the gauge sends to the screen. This module turns a recording into
the picture on the screen:

1. ``read_sr`` reads a sigrok/PulseView ``.sr`` file (a zip of raw samples).
2. ``spi_bytes`` pulls out the bytes: clock idles low, data read on the rising
   edge, most significant bit first, one byte per chip-select low. Each byte comes
   with the command/data line's level (low = command).
3. ``Screen`` plays those bytes into a model of the LCD controller (ST7565 family:
   ``B0``-``B8`` pick a page of 8 pixel rows, ``1x 0x`` pick a column, each data byte
   is one column of 8 pixels, lowest bit on top) and keeps the picture.
4. ``Screen.text`` / ``Screen.png`` show it.

The gauge sends the whole screen once at power-up and after that only what
changes, so a ``Screen`` is kept across recordings (``lcd-watch``).

The default channels match the tap wired on 2026-12-21: clock D4 (row 7), data
D3 (row 6), chip select D7 (row 10), command/data D5 (row 8). The analyzer only
listens; nothing here ever drives the gauge.
"""

from __future__ import annotations

import configparser
import re
import shutil
import struct
import subprocess
import time
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path

PAGES = 9          # 8 pages of pixels plus the controller's icon row
COLUMNS = 132      # the controller's memory; the glass shows about 128 of them
DEFAULT_CHANNELS = {"clock": 4, "data": 3, "select": 7, "command": 5}

SIGROK_PATHS = [r"C:\Program Files\sigrok\sigrok-cli\sigrok-cli.exe",
                r"C:\Program Files (x86)\sigrok\sigrok-cli\sigrok-cli.exe"]


# -- reading a recording ---------------------------------------------------------------
@dataclass
class Recording:
    samplerate: float          #: samples per second
    samples: bytes             #: one byte per sample, bit n = channel Dn (8 channels)


def _rate(text: str) -> float:
    m = re.match(r"\s*([\d.]+)\s*([kMG]?)Hz", text)
    if not m:
        raise ValueError(f"unknown sample rate {text!r}")
    return float(m.group(1)) * {"": 1, "k": 1e3, "M": 1e6, "G": 1e9}[m.group(2)]


def read_sr(path: Path) -> Recording:
    """Read a sigrok session file (8 or fewer logic channels, one byte per sample)."""
    with zipfile.ZipFile(path) as z:
        meta = configparser.ConfigParser()
        meta.read_string(z.read("metadata").decode())
        dev = meta["device 1"]
        if dev.get("unitsize", "1") != "1":
            raise ValueError("only 8-channel recordings (unitsize 1) are supported")
        prefix = dev.get("capturefile", "logic-1")
        names = [n for n in z.namelist() if n == prefix or n.startswith(prefix + "-")]
        names.sort(key=lambda n: int(n.rsplit("-", 1)[1]) if n != prefix else 0)
        data = b"".join(z.read(n) for n in names)
        return Recording(_rate(dev.get("samplerate", "12 MHz")), data)


def write_sr(path: Path, rec: Recording) -> None:
    """Write a recording as a sigrok session file (used by the tests)."""
    meta = ("[global]\nsigrok version=0.5.2\n\n[device 1]\ncapturefile=logic-1\ntotal probes=8\n"
            f"samplerate={rec.samplerate / 1e6:g} MHz\ntotal analog=0\n"
            + "".join(f"probe{i + 1}=D{i}\n" for i in range(8)) + "unitsize=1\n")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("version", "2")
        z.writestr("metadata", meta)
        z.writestr("logic-1-1", rec.samples)


# -- pulling out the bytes -------------------------------------------------------------
@dataclass
class Byte:
    t: float        #: seconds from the start of the recording
    value: int
    command: bool   #: the command/data line was low


def _plane(samples: bytes, bit: int) -> bytes:
    """One channel as a string of 0/1 bytes."""
    table = bytes((i >> bit) & 1 for i in range(256))
    return samples.translate(table)


def _rising(plane: bytes) -> list[int]:
    """Indexes where a 0/1 plane goes from 0 to 1 (the index of the first 1)."""
    return [m.start() + 1 for m in re.finditer(b"\x00(?=\x01)", plane)]


def spi_bytes(rec: Recording, channels: dict[str, int] | None = None) -> list[Byte]:
    ch = {**DEFAULT_CHANNELS, **(channels or {})}
    s = rec.samples
    clock = _plane(s, ch["clock"])
    select = _plane(s, ch["select"])
    edges = _rising(clock)
    cs_up = _rising(select)          # chip select released: any half byte is dropped
    out: list[Byte] = []
    value = bits = 0
    j = 0
    dmask, cmask, smask = 1 << ch["data"], 1 << ch["command"], 1 << ch["select"]
    for i in edges:
        while j < len(cs_up) and cs_up[j] <= i:
            value = bits = 0
            j += 1
        sample = s[i]
        if sample & smask:            # not selected: not for the screen
            value = bits = 0
            continue
        value = (value << 1) | (1 if sample & dmask else 0)
        bits += 1
        if bits == 8:
            out.append(Byte(i / rec.samplerate, value, not (sample & cmask)))
            value = bits = 0
    return out


# -- the screen ----------------------------------------------------------------------------
@dataclass
class Screen:
    ram: list[bytearray] = field(default_factory=lambda: [bytearray(COLUMNS) for _ in range(PAGES)])
    page: int | None = None
    column: int | None = None
    on: bool = True
    inverse: bool = False
    writes: list[tuple[float, int, int, bytes]] = field(default_factory=list)  #: (t, page, column, data)
    commands: list[tuple[float, int]] = field(default_factory=list)
    _hi: int = 0

    def lost_track(self) -> None:
        """A new recording starts mid-stream: don't trust the position until it's set again."""
        self.page = self.column = None

    def feed(self, data: list[Byte], t0: float = 0.0) -> None:
        run: bytearray | None = None
        run_at = (0.0, 0, 0)
        for b in data:
            if b.command:
                if run:
                    self.writes.append((run_at[0], run_at[1], run_at[2], bytes(run)))
                    run = None
                self._command(b.value, t0 + b.t)
                continue
            if self.page is None or self.column is None:
                continue                      # position unknown: can't place it
            if run is None:
                run, run_at = bytearray(), (t0 + b.t, self.page, self.column)
            if self.page < PAGES and self.column < COLUMNS:
                self.ram[self.page][self.column] = b.value
            run.append(b.value)
            self.column += 1
        if run:
            self.writes.append((run_at[0], run_at[1], run_at[2], bytes(run)))

    def _command(self, c: int, t: float) -> None:
        self.commands.append((t, c))
        if 0xB0 <= c <= 0xBF:
            self.page = c & 0x0F
        elif 0x10 <= c <= 0x1F:
            self._hi = c & 0x0F
            self.column = (self._hi << 4) | ((self.column or 0) & 0x0F)
        elif 0x00 <= c <= 0x0F:
            self.column = (self._hi << 4) | c
        elif c in (0xAE, 0xAF):
            self.on = c == 0xAF
        elif c in (0xA6, 0xA7):
            self.inverse = c == 0xA7
        elif c == 0xE2:  # reset
            self.page = self.column = None

    def pixel(self, x: int, y: int) -> bool:
        lit = bool((self.ram[y // 8][x] >> (y % 8)) & 1)
        return lit != self.inverse

    def text(self, pages: int = 8, first: int = 0, last: int = COLUMNS) -> str:
        """The picture as text: one line per pixel row, '#' for a dark pixel."""
        lines = []
        for y in range(pages * 8):
            lines.append("".join("#" if self.pixel(x, y) else "." for x in range(first, last)))
        return "\n".join(lines)

    def png(self, scale: int = 4, pages: int = 8) -> bytes:
        """The picture as a PNG: dark pixels on a pale green-grey, like the glass."""
        w, h = COLUMNS * scale, pages * 8 * scale
        rows = []
        for y in range(pages * 8):
            line = bytearray()
            for x in range(COLUMNS):
                line += (b"\x20" if self.pixel(x, y) else b"\xc8") * scale
            rows.extend([b"\x00" + bytes(line)] * scale)
        raw = b"".join(rows)

        def chunk(kind: bytes, body: bytes) -> bytes:
            return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def describe(screen: Screen, since: int = 0) -> list[str]:
    """One line per screen write since index ``since``: time, page, column, bytes."""
    return [f"{t:9.4f}s page {p} col {c:3d} ({len(d):3d} bytes) {d.hex(' ')}"
            for t, p, c, d in screen.writes[since:]]


# -- recording with the analyzer ---------------------------------------------------------
def find_sigrok() -> str | None:
    found = shutil.which("sigrok-cli")
    if found:
        return found
    for p in SIGROK_PATHS:
        if Path(p).exists():
            return p
    return None


def capture(out: Path, seconds: float = 3.0, rate: str = "12m", sigrok: str | None = None) -> Path:
    """Record from the analyzer (fx2lafw) with sigrok-cli. Only listens to the screen wires."""
    exe = sigrok or find_sigrok()
    if not exe:
        raise RuntimeError("sigrok-cli was not found. Install it from sigrok.org.")
    subprocess.run([exe, "-d", "fx2lafw", "--config", f"samplerate={rate}",
                    "--time", f"{int(seconds * 1000)}", "-o", str(out)],
                   check=True, capture_output=True, timeout=seconds + 30)
    return out


def save(screen: Screen, out_dir: Path, name: str = "screen") -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}.png").write_bytes(screen.png())
    (out_dir / f"{name}.txt").write_text(screen.text() + "\n", encoding="utf-8")


def main(args) -> int:
    channels = {k: v for k, v in (("clock", args.clock), ("data", args.data), ("select", args.select),
                                  ("command", args.command_line)) if v is not None}
    out = Path(args.out)
    screen = Screen()
    if args.command == "lcd-decode":
        for f in args.files:
            screen.lost_track()
            before = len(screen.writes)
            data = spi_bytes(read_sr(Path(f)), channels)
            screen.feed(data)
            print(f"{f}: {len(data)} bytes, {len(screen.writes) - before} screen writes")
            for line in describe(screen, before):
                print("  " + line)
        save(screen, out)
        print(f"Saved {out / 'screen.png'} and {out / 'screen.txt'}")
        return 0

    # lcd-watch: keep recording; the picture is kept between recordings
    out.mkdir(parents=True, exist_ok=True)
    log = open(out / "writes.log", "a", encoding="utf-8")
    t_start = time.time()
    n = 0
    try:
        while args.count == 0 or n < args.count:
            n += 1
            tmp = out / "last.sr"
            t0 = time.time() - t_start
            capture(tmp, args.seconds, args.rate)
            screen.lost_track()
            before = len(screen.writes)
            screen.feed(spi_bytes(read_sr(tmp), channels), t0)
            new = describe(screen, before)
            for line in new:
                log.write(line + "\n")
            log.flush()
            save(screen, out)
            if args.keep:
                shutil.copyfile(tmp, out / f"capture-{n:04d}.sr")
            print(f"recording {n}: {len(new)} screen writes", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        log.close()
    return 0
