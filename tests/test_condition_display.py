"""Visible HTML only. The independent Notebook fixture checks the evidence payload."""
import json
import re

import numpy as np

from lda.reports.experiment import generate_report
from tools.dev.report_conditions import extract, write_tdms


def record(root, pipette, number, name, amount, date="", **props):
    folder = root / f"Pipette-{pipette:02d}"
    folder.mkdir(exist_ok=True)
    md = dict(peptide=dict(type=name, concentration=amount, unit="µM", prepared=date),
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
