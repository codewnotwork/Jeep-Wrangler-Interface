"""ISO 15765-2 (ISO-TP) framing: how OBD messages longer than 7 bytes travel on CAN."""

from __future__ import annotations

PAD = 0x00


def single(payload: bytes) -> bytes:
    if len(payload) > 7:
        raise ValueError("too long for a single frame")
    return bytes([len(payload), *payload]).ljust(8, bytes([PAD]))


def segment(payload: bytes) -> list[bytes]:
    """The frames for one message: a single frame, or a first frame plus consecutive frames."""
    if len(payload) <= 7:
        return [single(payload)]
    if len(payload) > 0xFFF:
        raise ValueError("too long for ISO-TP")
    frames = [bytes([0x10 | (len(payload) >> 8), len(payload) & 0xFF, *payload[:6]])]
    rest, sn = payload[6:], 1
    while rest:
        frames.append(bytes([0x20 | (sn & 0x0F), *rest[:7]]).ljust(8, bytes([PAD])))
        rest, sn = rest[7:], sn + 1
    return frames


def flow_control(block_size: int = 0, st_min: int = 0) -> bytes:
    """"Clear to send": the frame a receiver sends after a first frame."""
    return bytes([0x30, block_size, st_min]).ljust(8, bytes([PAD]))


def st_min_seconds(code: int) -> float:
    if code <= 0x7F:
        return code / 1000
    if 0xF1 <= code <= 0xF9:
        return (code - 0xF0) / 10000
    return 0.127


class Reassembler:
    """Collects one incoming message. ``feed`` returns the whole payload when done."""

    def __init__(self) -> None:
        self.expected = 0
        self.buf = b""
        self.next_sn = 1

    @property
    def busy(self) -> bool:
        return self.expected > 0

    def feed(self, frame: bytes) -> tuple[str, bytes | None]:
        """Returns (kind, payload): kind is single, first, consecutive, flow or bad."""
        if not frame:
            return "bad", None
        pci = frame[0] >> 4
        if pci == 0:
            n = frame[0] & 0x0F
            if not 1 <= n <= len(frame) - 1:
                return "bad", None
            self.expected = 0
            return "single", bytes(frame[1:1 + n])
        if pci == 1:
            self.expected = ((frame[0] & 0x0F) << 8) | frame[1]
            self.buf = bytes(frame[2:8])
            self.next_sn = 1
            return "first", None
        if pci == 2:
            if not self.busy or frame[0] & 0x0F != self.next_sn & 0x0F:
                self.expected = 0
                return "bad", None
            self.buf += bytes(frame[1:8])
            self.next_sn += 1
            if len(self.buf) >= self.expected:
                payload, self.expected = self.buf[: self.expected], 0
                return "consecutive", payload
            return "consecutive", None
        if pci == 3:
            return "flow", None
        return "bad", None
