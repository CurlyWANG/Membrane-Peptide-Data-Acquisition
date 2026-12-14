"""Single writer. A dead writer can strand a lock, so readers never wait."""

from dataclasses import dataclass
from multiprocessing.shared_memory import SharedMemory
from struct import Struct

import numpy as np

WIDTH, HEIGHT = 1280, 1024
PIXELS = WIDTH * HEIGHT
HEADER = Struct("<QqQII")
STRIDE = HEADER.size + PIXELS
SLOTS = 3


@dataclass
class Frame:
    pixels: np.ndarray
    number: int
    arrival_ns: int
    width: int
    height: int
    sequence: int


class Ring:
    def __init__(self, locks, name=None):
        self.locks = locks
        self.owner = name is None
        self.memory = SharedMemory(name, create=self.owner, size=STRIDE*SLOTS)
        self.sequence = 0

    def write(self, data, number, arrival):
        assert len(data) == PIXELS
        slot = self.sequence % SLOTS
        offset = slot * STRIDE
        with self.locks[slot]:
            self.memory.buf[offset+HEADER.size:offset+STRIDE] = data
            self.sequence += 1
            HEADER.pack_into(self.memory.buf, offset, self.sequence, number, arrival, WIDTH, HEIGHT)

    def latest(self, after_sequence=0):
        candidates = []
        for slot, lock in enumerate(self.locks):
            if lock.acquire(False):
                try:
                    seq = HEADER.unpack_from(self.memory.buf, slot * STRIDE)[0]
                    if seq > after_sequence:
                        candidates.append((seq, slot))
                finally:
                    lock.release()
        for _, slot in sorted(candidates, reverse=True):
            lock = self.locks[slot]
            if lock.acquire(False):
                try:
                    offset = slot * STRIDE
                    seq, number, arrival, w, h = HEADER.unpack_from(self.memory.buf, offset)
                    pixels = np.ndarray((h, w), np.uint8, self.memory.buf, offset+HEADER.size)
                    return Frame(pixels.copy(), number, arrival, w, h, seq)
                finally:
                    lock.release()
        return None

    def close(self):
        self.memory.close()
        if self.owner:
            self.memory.unlink()
