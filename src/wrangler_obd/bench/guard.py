"""The bench's safety rule: only ever pretend to be an engine computer on the bench.

The bench board answers OBD requests as if it were the Jeep's engine computer.
That must never happen on a real vehicle, where the real computers answer too.
This module decides when answering is allowed. It runs on the Feather itself
(CircuitPython) and in the tests, so it uses only plain Python: no typing,
dataclasses or f-string tricks.

The rule:

1. The board starts listening: it sends no messages (it only acknowledges
   frames, as every CAN node does, which the gauge needs on a bench where
   nothing else would). It may be switched to answering ("armed") only after it has listened
   for ``LISTEN_S`` seconds, heard at least one OBD request (the gauge asking),
   and heard nothing else at all: no engine computer answering and no other
   traffic. On a vehicle, the engine computer answers the gauge's first request
   within milliseconds, so arming is refused.
2. While armed, hearing any reply from an engine-computer address, or any frame
   that is not an OBD request, means another computer is on the bus. The board
   trips: it stops answering and stays that way until it is reset.
3. It only ever transmits on the reply addresses 7E8-7EF. It never sends a
   request, so it cannot ask anything of a real computer or command anything.
4. If the PC program stops checking in for ``QUIET_S`` seconds while armed,
   the board stops answering.
"""

LISTENING = "listening"
ARMED = "armed"
TRIPPED = "tripped"

LISTEN_S = 3.0
QUIET_S = 5.0

FUNCTIONAL = 0x7DF


def is_request(can_id, extended=False):
    """A frame from a scan tool or gauge: functional 7DF or physical 7E0-7E7, or any
    29-bit frame whose source address (low byte) is F1, the address OBD reserves for
    external test equipment. A gauge's protocol scan sends 29-bit requests too, and
    they must not count as "other traffic". Replies (to F1) are never requests."""
    if extended:
        return (can_id & 0xFF) == 0xF1 and not is_reply(can_id, True)
    return can_id == FUNCTIONAL or 0x7E0 <= can_id <= 0x7E7


def is_reply(can_id, extended=False):
    """A reply from a vehicle computer (7E8-7EF, or the 29-bit equivalent)."""
    if extended:
        return (can_id & 0xFFFFFF00) == 0x18DAF100
    return 0x7E8 <= can_id <= 0x7EF


def may_send(can_id, extended=False):
    """The only frames the bench may put on the wire: engine-computer replies, 11-bit."""
    return (not extended) and 0x7E8 <= can_id <= 0x7EF


class Guard:
    def __init__(self, now, listen_s=LISTEN_S, quiet_s=QUIET_S):
        self.listen_s = listen_s
        self.quiet_s = quiet_s
        self.state = LISTENING
        self.reason = ""
        self._restart(now)

    def _restart(self, now):
        self.listen_from = now
        self.requests = 0
        self.foreign = ""      # first non-request frame heard while listening
        self.last_checkin = now

    def heard(self, can_id, extended, now):
        """Record a received frame. Returns True if this frame tripped the guard."""
        if is_request(can_id, extended):
            if self.state == LISTENING:
                self.requests += 1
            return False
        what = ("reply from %X: another computer is answering" % can_id) if is_reply(can_id, extended) \
            else ("frame %X: this bus has other traffic" % can_id)
        if self.state == ARMED:
            self.state = TRIPPED
            self.reason = what
            return True
        if self.state == LISTENING and not self.foreign:
            self.foreign = what
        return False

    def why_not(self, now):
        """Why arming is refused right now, or "" if it is allowed."""
        if self.state == TRIPPED:
            return "tripped earlier (" + self.reason + "); press the board's reset button"
        if self.state == ARMED:
            return ""
        if self.foreign:
            return "heard " + self.foreign + ", so this is not the bench"
        if now - self.listen_from < self.listen_s:
            return "still listening (%.1f s of %.1f s)" % (now - self.listen_from, self.listen_s)
        if not self.requests:
            return "no request heard yet: is the gauge plugged in and switched on?"
        return ""

    def arm(self, now):
        if self.why_not(now):
            return False
        self.state = ARMED
        self.last_checkin = now
        return True

    def checkin(self, now):
        self.last_checkin = now

    def check_quiet(self, now):
        """Returns True if the PC went quiet and the board should stop answering."""
        if self.state == ARMED and now - self.last_checkin > self.quiet_s:
            self.state = LISTENING
            self._restart(now)
            return True
        return False

    def disarm(self, now):
        if self.state == ARMED:
            self.state = LISTENING
            self._restart(now)
