from lda.hardware.config import ChannelConfig, HardwareProfile, default_profile
from lda.hardware.simulated_daq import SimulatedDAQ


def dev():
    return SimulatedDAQ.discover()[0]


def test_default_profile_is_valid():
    assert default_profile().validate(dev()) == []


def test_duplicate_names_and_physical_channels():
    p = default_profile()
    p.channels[1].name = p.channels[0].name
    p.channels[1].physical = p.channels[0].physical
    errs = " ".join(p.validate())
    assert "Duplicate channel names" in errs
    assert "used more than once" in errs


def test_zero_scale_rejected():
    p = default_profile()
    p.channels[0].scale = 0
    assert any("scale" in e for e in p.validate())


def test_differential_pair_conflict():
    p = default_profile()
    p.channels[0].terminal = "Differential"          # ai0 differential uses ai8
    p.channels.append(ChannelConfig(id="ai_x", name="Z DET", direction="input", physical="ai8"))
    assert any("uses ai8" in e for e in p.validate())


def test_output_limits_beyond_daq_range():
    p = default_profile()
    cmd = p.outputs()[0]
    cmd.out_max = 2000.0                               # 2000 mV / 100 mV/V = 20 V > ±10 V
    assert any("beyond" in e for e in p.validate())


def test_rate_limit_from_device():
    p = default_profile()
    p.sample_rate = 300_000                            # 2 × 300 kS/s > 500 kS/s aggregate
    assert any("exceeds" in e for e in p.validate(dev()))


def test_missing_physical_channel_on_device():
    p = default_profile()
    p.channels[0].physical = "ai40"
    assert any("does not exist" in e for e in p.validate(dev()))


def test_profile_roundtrip(tmp_path):
    p = default_profile()
    f = tmp_path / "hw.json"
    p.save(f)
    q = HardwareProfile.load(f)
    assert q.to_dict() == p.to_dict()


def test_amplifier_scaling():
    p = default_profile()
    p.amplifier.alpha, p.amplifier.beta = 10, 0.1     # 1 mV/pA
    p.amplifier.apply_to(p.channels)
    im = p.channel("ai_im")
    assert im.scale == 1000.0 and im.unit == "pA"
    assert p.channel("ao_cmd").scale == 100.0
    assert p.channel("ai_vm").to_physical(1.0) == 100.0
