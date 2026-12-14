import time
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageDraw

from .frames import HEIGHT, WIDTH
from .nikon_backend import Nikon, options


class Simulated(Nikon):
    # Exercise the same SDK boundary without importing COM or opening a device.
    def __init__(self, publish, fault=None):
        self.publish = publish
        self.error = None
        self.stream = self
        size = SimpleNamespace(DisplayString="1280x1024", RawValue=SimpleNamespace(value=1))
        self.Resolution = SimpleNamespace(EnumSet=SimpleNamespace(
            Count=SimpleNamespace(value=1), Item={1: (size,)}.__getitem__))
        self.fault = fault
        self.live = self.auto = False
        self.ms, self.gain = 40, 1
        self.number = 0
        self.y, self.x = np.ogrid[:HEIGHT, :WIDTH]

    def info(self):
        return dict(model="Simulated", resolution=options(self.Resolution)[0][0], format="Y8",
                    auto_available=True, auto=self.auto, mode="Auto" if self.auto else "Manual", exposure_ms=self.ms,
                    exposure_display=f"{self.ms:g} ms", exposure_raw=self.ms,
                    exposure_range=[1, 5000], gain=self.gain, gain_range=[0, 4])

    def connect(self):
        if self.fault == "connect":
            raise RuntimeError("simulated connection failure")
        return self.info()

    def set_auto(self, enabled):
        self.auto = enabled
        if enabled:
            self.ms = 40 / max(self.gain, 0.1)
        return self.info()

    def set_gain(self, gain):
        self.gain = min(4, max(0, gain))
        return self.set_auto(self.auto)

    def set_exposure(self, ms):
        self.ms = min(5000, max(1, ms))
        return self.set_auto(False)

    def snapshot(self, bits):
        phase = time.monotonic()
        cx = 640 + 450*np.sin(phase)
        cy = 512 + 300*np.cos(phase)
        spot = np.maximum(0, 1 - ((self.x-cx)**2 + (self.y-cy)**2)/12000)
        level = (20 + self.x/12 + 140*spot) * self.gain*self.ms/40
        image = Image.fromarray(level.clip(0, 255).astype(np.uint8))
        ImageDraw.Draw(image).text((4, 4), str(self.number), fill=255)
        pixels = np.asarray(image)
        return pixels if bits == 8 else pixels.astype(np.uint16) << 8

    def ReadBuffer(self):
        data = self.snapshot(8).tobytes()
        return len(data), data.decode("utf-16-le", "surrogatepass")

    def start(self):
        self.live = True
        self.next_frame = time.monotonic()

    def pump(self):
        time.sleep(.005)
        if self.live and time.monotonic() >= self.next_frame:
            if self.fault == "hang":
                time.sleep(3600)
            self.next_frame = time.monotonic() + (self.ms+60)/1000
            self.number += 1
            invalid = self.fault == "invalid" and self.number % 2 == 0
            self.OnNewImage(None, 0, -1 if invalid else self.number)
            if self.error is not None:
                error, self.error = self.error, None
                raise error

    def stop(self):
        self.live = False

    def disconnect(self):
        self.stop()
