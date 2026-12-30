"""A local speech edge can close the input gate without waiting for Qt or a network round trip."""

import threading


class SpeechGate:
    """Release only the speech turn whose decision has arrived."""

    def __init__(self):
        self._lock = threading.Lock()
        self.blocked = False
        self.turn = 0

    def hold(self):
        with self._lock:
            self.turn += 1
            self.blocked = True
            return self.turn

    def release(self, turn):
        with self._lock:
            if turn != self.turn or not self.blocked:
                return False
            self.blocked = False
            return True

    def invalidate(self):
        with self._lock:
            self.turn += 1
            self.blocked = False


class LocalStop(threading.Event):
    """Local workflow workers already check this token before each native operation."""

    def __init__(self, gate):
        super().__init__()
        self.gate = gate
        self.owner = threading.get_ident()

    def is_set(self):
        if self.gate.blocked and threading.get_ident() != self.owner:
            while self.gate.blocked and not super().wait(.012):
                pass
        return super().is_set()

    def wait(self, timeout=None):
        return super().wait(timeout) or self.is_set()


class SpeechDetector:
    """20 ms mono input. Two voiced blocks reject isolated spikes. Release after 300 ms of quiet."""

    def __init__(self):
        self.floor = .0015
        self.voiced = self.quiet = 0
        self.talking = False

    def feed(self, pcm):
        import numpy as np

        level = float(np.std(pcm))
        threshold = max(.005 if self.talking else .008, min(.055, self.floor * (2 if self.talking else 3.4)))
        if level > threshold:
            self.voiced += 1
            self.quiet = 0
            if not self.talking and self.voiced >= 2:
                self.talking = True
                return "on"
        else:
            self.voiced = 0
            self.quiet += 1
            if self.talking and self.quiet >= 15:
                self.talking = False
                return "off"
            if not self.talking:
                self.floor += .04 * (level - self.floor)
        return None
