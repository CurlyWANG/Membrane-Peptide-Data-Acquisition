"""Hardware backends. Add new DAQ families by registering them in BACKENDS."""
from .base import DAQBackend, DeviceInfo, HardwareError  # noqa: F401
from .simulated_daq import SimulatedDAQ
from .ni_daq import NIDAQBackend

BACKENDS = {
    "simulated": SimulatedDAQ,
    "nidaqmx": NIDAQBackend,
}
BACKEND_LABELS = {"simulated": "Simulation", "nidaqmx": "NI-DAQmx"}


def backend_class(name: str):
    try:
        return BACKENDS[name]
    except KeyError:
        raise ValueError(f"Unknown hardware backend '{name}'") from None


def discover(name: str) -> list[DeviceInfo]:
    return backend_class(name).discover()
