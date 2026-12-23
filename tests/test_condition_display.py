"""Visible HTML only. The independent Notebook fixture checks the evidence payload."""
import json
import re

import numpy as np
import pytest

from lda.reports.condition_display import concentration
from lda.reports.experiment import generate_report
from tools.dev.report_conditions import extract, write_tdms


def record(root, pipette, number, name, amount, date="", unit="µM", **props):
    folder = root / f"Pipette-{pipette:02d}"
    folder.mkdir(exist_ok=True)
    md = dict(peptide=dict(type=name, concentration=amount, unit=unit, prepared=date),
              lipid=dict(type="E.coli", concentration="10mg/ml", prepared="2026.10.26 13:05"),
              electrolyte=dict(composition="KCl", concentration="150mM", ph=7, prepared="unknown & pending"),
              amplifier=dict(model="Generic", alpha=pipette, beta=1),
              media=dict(cell="Cell1"))
    write_tdms(folder / f"{number:04d}-DT.tdms", np.zeros(50), metadata=md, **props)


def sections(root):
    page = generate_report(root).read_text(encoding="utf-8")
    top = page.split('<div class="grid4">')[1].split('<div class="kpis">')[0]
    overview = page.split('<table class="review-table">')[1].split('</table>')[0]
    summaries = re.findall(r'<span class="pmeta">(.*?)</span></summary>', page)
    return top, overview, summaries, page


def test_single_value_uses_recording_dates_and_preserves_raw_metadata(tmp_path):
    (tmp_path / "experiment.json").write_text(json.dumps(dict(peptide=dict(type="stale"))))
    record(tmp_path, 1, 1, "Nisin", "10", "2026/12/18")
    record(tmp_path, 1, 2, " Nisin ", "10µM", "2026-12-18T14:02:00Z")
    top, overview, summaries, page = sections(tmp_path)
    assert "stale" not in top and "Multiple" not in top
    assert "150 mM · KCl · pH 7" in top and "unknown &amp; pending" in top
    assert "E.coli · 10 mg/ml" in top and "2026-10-26" in top and "2026-12-18" in top
    assert "Generic · alpha 1 · beta 1" in top and top.count("1 kHz") == 1
    assert "Nisin · 10 µM" in top and "Cell1 · E.coli · Nisin · 10 µM" in summaries[0]
    assert '<td class="pip-measures">—<small>Nisin · 10 µM</small>' in overview
    assert extract(page)["recordings"][0]["metadata"]["peptide"]["prepared"] == "2026/12/18"
    record(tmp_path, 1, 3, "Nisin", 10, "2026-12-19")
    top = sections(tmp_path)[0]
    assert "Nisin · 10 µM" in top and "2026-12" not in top and "2026-10-26" in top


def test_five_pipettes_and_sampling_rates(tmp_path):
    for pip, amount in enumerate(("7.5", "5", "10", "10", "100"), 1):
        record(tmp_path, pip, 1, "Alamethicin" if pip < 4 else "Nisin", amount, "2026/12/18",
               rate=1000 if pip < 4 else 2000)
    top, overview, summaries, _ = sections(tmp_path)
    assert top.count('data-en="Multiple (5)">多个（5 种）') == 2
    assert top.count('<a href="#pips"><span data-en="See Pipette overview">见 Pipette 总览') == 2
    assert "2026-12-18" not in top and "Nisin" not in top and "1 kHz / 2 kHz" in top
    assert "Resistance / Peptide" in overview and "电阻 / 肽" in overview
    assert "Nisin · 100 µM" in summaries[4] and "Alamethicin · 7.5 µM" in summaries[0]


def test_fallback_only_without_readable_lda(tmp_path):
    (tmp_path / "experiment.json").write_text(json.dumps(dict(peptide=dict(
        type="old", concentration="5", unit="mg/ml", prepared="2026/02/30"))))
    top = sections(tmp_path)[0]
    assert "old · 5 mg/ml" in top and "2026/02/30" in top
    record(tmp_path, 1, 1, "", "")
    top, overview, summaries, _ = sections(tmp_path)
    assert "old" not in top and "µM" not in top
    assert '<td class="pip-measures">—<small>—</small>' in overview
    assert summaries[0].endswith("E.coli")


def test_first_occurrence_and_resistance_only(tmp_path):
    record(tmp_path, 1, 1, "A", "10", second=20)
    record(tmp_path, 1, 2, "B", "5", second=10)
    record(tmp_path, 1, 3, "B", "5", second=30)
    record(tmp_path, 2, 10000, "A", "10", start_time_estimate="")
    record(tmp_path, 2, 9999, "B", "5", start_time_estimate="")
    (tmp_path / "Reports").mkdir()
    (tmp_path / "Reports/curation.json").write_text(json.dumps(dict(
        experiment=tmp_path.name, estimate_columns=["起始电阻", "最高电阻", "历史 BV", "EP 阈值", "其他"],
        pipettes={"P01": dict(estimates=["4 MΩ", "2 GΩ", "300 mV", "220 mV", "extra"],
                              resistance=3, bare_resistance_mohm=5)})))
    _, overview, summaries, page = sections(tmp_path)
    pair = "B · 5 µM、A · 10 µM"
    assert overview.count(pair) == 2 and all(pair in row for row in summaries)
    for value in ("4 MΩ", "2 GΩ", "3 MΩ", "5 MΩ"):
        assert value in overview
    for value in ("300 mV", "220 mV", "extra"):
        assert value not in overview and value in summaries[0] and value in page.split('class="auto-table"')[1].split("</table>")[0]


def test_curation_overrides_recorded_fields_without_changing_evidence(tmp_path):
    record(tmp_path, 1, 1, "Nisin", "10", "2026/10/26")
    record(tmp_path, 2, 1, "Other", "10", "2026/10/26")
    (tmp_path / "Reports").mkdir()
    (tmp_path / "Reports/curation.json").write_text(json.dumps(dict(
        experiment=tmp_path.name,
        conditions=dict(lipid=dict(type="DPhPC"), peptide=dict(type="Alamethicin"),
                        electrolyte=dict(ph=8), amplifier=dict(alpha=3)),
        pipettes={"P01": dict(peptide="P01 override · 5 µM")})))
    top, overview, summaries, page = sections(tmp_path)
    assert "150 mM · KCl · pH 8" in top and "Generic · alpha 3 · beta 1" in top
    assert "DPhPC · 10 mg/ml" in top and "Alamethicin · 10 µM" in top and "2026-10-26" in top
    assert "Multiple" not in top and "P01 override" not in top
    for row, expected in zip(summaries, ("P01 override · 5 µM", "Alamethicin · 10 µM"), strict=True):
        assert f"DPhPC · {expected}" in row and expected in overview
    assert overview.count("DPhPC") == 2 and "Nisin" not in overview and "E.coli" not in overview
    original = extract(page)["recordings"][0]["metadata"]
    assert original["peptide"]["type"] == "Nisin" and original["lipid"]["type"] == "E.coli"


def test_recorded_pipette_info_is_not_a_peptide_override(tmp_path):
    folder = tmp_path / "Pipette-01"
    folder.mkdir()
    write_tdms(folder / "0001-DT.tdms", np.zeros(50), metadata=dict(pipette=dict(peptide="stale")))
    _, overview, summaries, _ = sections(tmp_path)
    assert "stale" not in overview and "stale" not in summaries[0]


def test_micro_units_ranges_and_approximate_concentrations(tmp_path):
    for seq, amount in enumerate(("10-20", "10-20 μM", "~5", "~5μM", "10μM", "10"), 1):
        record(tmp_path, 1, seq, "A", amount, unit="μM" if seq % 2 else "µM")
    top, overview, summaries, _ = sections(tmp_path)
    expected = "A · 10-20 µM、A · ~5 µM、A · 10 µM"
    assert "Multiple (3)" in top and expected in overview and expected in summaries[0]


def test_dated_then_undated_with_unreadable_and_missing_metadata(tmp_path):
    from nptdms import ChannelObject, RootObject, TdmsWriter

    (tmp_path / "experiment.json").write_text(json.dumps(dict(peptide=dict(type="stale"))))
    record(tmp_path, 1, 1, "C", 1, start_time_estimate="")
    record(tmp_path, 1, 2, "B", 2, second=30)
    record(tmp_path, 1, 3, "A", 3, second=10)
    record(tmp_path, 1, 4, "D", 4, start_time_estimate="")
    folder = tmp_path / "Pipette-01"
    (folder / "0005-broken.tdms").write_bytes(b"bad")
    with TdmsWriter(folder / "0006-no-metadata.tdms") as writer:
        writer.write_segment([RootObject(dict(schema="LDA-Studio/1", sample_rate=1000)),
                              ChannelObject("Raw", "Current", np.zeros(50))])
    top, overview, summaries, page = sections(tmp_path)
    expected = "A · 3 µM、B · 2 µM、C · 1 µM、D · 4 µM"
    assert "Multiple (4)" in top and "stale" not in top and "无法读取录制" in page
    assert expected in overview and expected in summaries[0]
    assert len(extract(page)["recordings"]) == 6


def test_resistance_column_names():
    from lda.reports.timeline import is_resistance_column

    for name in ("起始电阻", "最高电阻", "裸管电阻", "成膜后电阻", "登记管阻", "Initial R", "Resistance"):
        assert is_resistance_column(name), name
    for name in ("历史 BV", "EP 击穿", "EP 1 nA 阈值", "breakdown", "threshold", "R threshold", "其他"):
        assert not is_resistance_column(name), name


@pytest.mark.parametrize("text, unit, expected", [
    ("10 mM", "µM", "10 mM"),
    ("5 mg/ml", "µM", "5 mg/ml"),
    ("10 µM", "mM", "10 µM"),
    ("10-20 mM", "µM", "10-20 mM"),
    ("abc", "µM", "abc"),
    ("10", "µM", "10 µM"),
    ("10mM", "µM", "10 mM"),
    ("10-20mM", "µM", "10-20 mM"),
    ("10-20", "µM", "10-20 µM"),
    ("~5", "µM", "~5 µM"),
    ("1e-3", "µM", "1e-3 µM"),
    ("0.5 µM alamethicin", "mM", "0.5 µM alamethicin"),
    ("1e-3μM", "mM", "1e-3 µM"),
    ("10%", "µM", "10 %"),
    ("10mg/ml", "", "10 mg/ml"),
])
def test_concentration_prefers_embedded_unit(text, unit, expected):
    assert concentration(text, unit) == expected


def test_preserve_greek_mu_in_peptide_name_and_override(tmp_path):
    record(tmp_path, 1, 1, "μ-conotoxin", "10", unit="μM")
    top, overview, summaries, _ = sections(tmp_path)
    for part in (top, overview, summaries[0]):
        assert "μ-conotoxin · 10 µM" in part
    (tmp_path / "Reports/curation.json").write_text(json.dumps(dict(
        experiment=tmp_path.name, pipettes={"P01": dict(peptide="μ-conotoxin (confirmed)")})))
    _, overview, summaries, _ = sections(tmp_path)
    assert "μ-conotoxin (confirmed)" in overview and "μ-conotoxin (confirmed)" in summaries[0]
