import os
import time
from pathlib import Path
from tempfile import gettempdir
from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QLockFile
from PIL import Image, ImageDraw

from .frames import HEIGHT, WIDTH
from .nikon_backend import Nikon, gain_fields, options


class LP_tagVARIANT:
    """Opaque second argument, like the Nikon event pointer."""


class Parameter:
    RawValue = 1

    @property
    def EnumSet(self):
        error = RuntimeError("EnumSet unavailable (-536739836)")
        error.hresult = -536739836
        raise error


class Gain(Parameter):
    RangeLowerLimit = 0
    RangeHigherLimit = 22
    # Synthetic display labels only. Never use these to calibrate a camera.
    labels = ("0.90x 1.00x 1.40x 1.50x 1.60x 1.80x 2.00x 2.20x 2.40x 2.60x "
              "2.80x 3.00x 3.20x 3.50x 3.80x 4.00x 4.50x 5.00x 5.50x 6.00x "
              "7.00x 8.00x 9.00x").split()

    @property
    def DisplayString(self):
        return self.labels[self.RawValue]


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
        self.ms = 40
        self.exposure = SimpleNamespace(Gain=Gain())
        self.TransformGamma = Parameter()
        self.ctrl = self
        self._locked = False
        lock_dir = Path(os.environ.get("LDA_SIM_CAMERA_LOCK_DIR", gettempdir()))
        self._connection = QLockFile(str(lock_dir / "lda-simulated-nikon.lock"))
        self._connection.setStaleLockTime(0)
        self.number = 0
        self.y, self.x = np.ogrid[:HEIGHT, :WIDTH]

    def LockDevice(self, timeout):
        if self._locked:
            raise RuntimeError("Device lock is not reentrant")
        self._locked = True

    def UnlockDevice(self):
        if not self._locked:
            raise RuntimeError("Device is not locked")
        self._locked = False

    def details(self, *, limits=False):
        return dict(DetailedGain=dict(DisplayString=self.exposure.Gain.DisplayString,
                                      RawValue=self.exposure.Gain.RawValue),
                    DetailedTime=dict(DisplayString=f"{self.ms:g} ms", RawValue=self.ms))

    def info(self):
        return dict(model="Simulated", contrast=None, resolution=options(self.Resolution)[0][0], format="Y8",
                    auto_available=True, auto=self.auto, mode="Auto" if self.auto else "Manual", exposure_ms=self.ms,
                    exposure_display=f"{self.ms:g} ms", exposure_raw=self.ms,
                    exposure_options=[(f"{ms} ms", ms) for ms in (1, 5, 10, 20, 25, 40, 55, 100, 500, 1000, 5000)],
                    exposure_range=[1, 5000], **self.gain_info())

    def connect(self):
        if self.fault == "connect":
            raise RuntimeError("simulated connection failure")
        if self._connection.isLocked() or not self._connection.tryLock(0):
            raise RuntimeError("Simulated camera is already connected")
        return self.info()

    def _multiplier(self):
        gain = self.exposure.Gain
        return gain_fields(gain.RawValue, gain.DisplayString)["gain_multiplier"]

    def set_auto(self, enabled):
        self.auto = enabled
        if enabled:
            self.ms = 40 / self._multiplier()
        return self.info()

    def set_gain(self, gain):
        super().set_gain(gain)
        return self.set_auto(self.auto)

    def set_exposure(self, ms):
        self.ms = min(5000, max(1, ms))
        return self.set_auto(False)

    def snapshot(self, bits):
        phase = time.monotonic()
        cx = 640 + 450*np.sin(phase)
        cy = 512 + 300*np.cos(phase)
        spot = np.maximum(0, 1 - ((self.x-cx)**2 + (self.y-cy)**2)/12000)
        level = (20 + self.x/12 + 140*spot) * self._multiplier() * self.ms / 40
        image = Image.fromarray(level.clip(0, 255).astype(np.uint8))
        ImageDraw.Draw(image).text((4, 4), str(self.number), fill=255)
        pixels = np.asarray(image)
        return pixels if bits == 8 else pixels.astype(np.uint16) << 8

    def ReadBuffer(self):
        if self.fault == "read_error":
            raise RuntimeError("simulated read failure")
        if self.fault == "short_buffer":
            return 1, b"x"
        data = self.snapshot(8).tobytes()
        return len(data), data.decode("utf-16-le", "surrogatepass")

    def start(self):
        self.lock()
        self.number = -1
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
            self.OnNewImage(None, -1 if invalid else self.number, LP_tagVARIANT())
            if self.error is not None:
                error, self.error = self.error, None
                raise error

    def stop(self):
        if self.live:
            self.live = False
            self.unlock()

    def disconnect(self):
        self.stop()
        self._connection.unlock()
