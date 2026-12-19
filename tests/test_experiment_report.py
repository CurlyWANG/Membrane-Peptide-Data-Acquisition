import json
import time
from pathlib import Path

import numpy as np
from nptdms import ChannelObject, RootObject, TdmsWriter
from PySide6.QtCore import QSettings
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import QApplication

from lda.core.workstation import Workstation
from lda.hardware.config import default_profile
from lda.reports.experiment import generate_report
from lda.storage.file_manager import ExperimentManager
from lda.storage.media_index import register
from lda.storage.report_files import journal_dir
from lda.ui.main_window import MainWindow


def test_report_joins_local_sources_and_leaves_inputs_unchanged(tmp_path):
    manager = ExperimentManager(tmp_path / "Data", simulated=True)
    manager.metadata["experiment"].update(id="E & 1", notes="<现场记录>")
    manager.save()
    folder = manager.folder()
    root = folder.parent
    tdms = folder / "IV #1.tdms"
    with TdmsWriter(tdms) as writer:
        writer.write_segment([RootObject({"schema": "LDA-Studio/1", "simulated": True, "file_status": "completed",
                                         "integrity": "ok", "sample_rate": 2000}),
                              ChannelObject("Raw", "Current", np.arange(2000.), {"physical_unit": "pA"})])

    index = tmp_path / "earlier media root" / "E & 1" / "media_index.sqlite"
    index.parent.mkdir(parents=True)
    photo = index.parent / "cell #1.png"
    thumb = QImage(12, 12, QImage.Format_RGB32)
    thumb.fill(0x00BB77)
    assert thumb.save(str(photo))
    register(index, "photo", photo, manager.experiment_id, 1, "Cell1")
    register(index, "video", index.parent / "lost.mp4", manager.experiment_id, 1, "Cell1")
    register(index, "photo", index.parent / "other-exp.jpg", "Other experiment", 1, "Cell1")
    manager.add_event("Note", "人工观察", 0, tdms.name, {"source": "user", "media_index": str(index)})
    manager.log_protocol_run({"name": "IV only", "state": "Aborted", "recording": None})
    events = journal_dir(folder) / "events.jsonl"
    events.write_bytes(events.read_bytes() * 2 + b'{broken line}\n')
    psd = folder / "PSD" / tdms.stem
    psd.mkdir(parents=True)
    (psd / "+150.csv").write_text("frequency_Hz,PSD_pA^2_per_Hz\n")
    (psd / "groups.json").write_text(json.dumps({"source": tdms.name, "channel": "ai_im", "groups": [
        {"voltage_mV": 150, "duration_s": 10, "file": "+150.csv"}]}))
    originals = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    result = generate_report(root)
    text = result.read_text(encoding="utf-8")
    assert result.name == "E & 1 Report.html"
    assert text.count('<div class="kpi">') == 8
    assert 'id="hl"' not in text and 'href="#hl"' not in text
    assert 'data-f="HL"' in text and 'data-f="PH"' in text
    for item in ("E &amp; 1", "&lt;现场记录&gt;", "IV%20%231.tdms", "模拟采集", "pA", "<svg",
                 "Aborted", "未关联录制", "%2B150.csv", "data:image/jpeg;base64,", "lost.mp4", "文件缺失", "第 3 行"):
        assert item in text
    assert text.count("人工观察") == 3  # file note, timeline tooltip and one journal event
    assert 'id="report-language"' in text
    assert '<option value="保留" data-en="Keep">保留</option>' in text
    assert 'data-en="Photos &amp; videos"' in text and 'Could not read line 3' in text
    assert 'data-en="Analysis note"' in text
    assert "other-exp.jpg" not in text
    assert generate_report(root) == result
    assert all(p.read_bytes() == data for p, data in originals.items())


def test_partial_file_and_unavailable_media_do_not_hide_other_records(tmp_path):
    exp = ExperimentManager(tmp_path)
    exp.save()
    folder = exp.folder()
    (folder / "damaged.tdms").write_bytes(b"invalid")
    exp.add_event("Note", "still available", extra={"media_index": "../absent/media_index.sqlite"})
    report = generate_report(folder.parent).read_text(encoding="utf-8")
    assert "无法读取录制" in report and "still available" in report and "媒体索引不可用" in report
    assert not (folder.parent / "absent").exists()


def test_gallery_embeds_actual_video_frame_and_distinguishes_missing_files(tmp_path):
    from base64 import b64decode
    from io import BytesIO
    import re
    from PIL import Image

    manager = ExperimentManager(tmp_path)
    manager.save()
    root = manager.folder().parent
    index = root / "media_index.sqlite"
    movie = root / "clip #1.mp4"
    movie.write_bytes((Path(__file__).parent / "fixtures/red-frame.mp4").read_bytes())
    damaged = root / "incomplete.mp4"
    damaged.write_bytes(b"partial recording")
    for path, pipette, start in [(damaged, 1, 2000), (movie, 1, 1000), (root / "lost.mp4", 2, 1500)]:
        register(index, "video", path, manager.experiment_id, pipette, "Cell1", start)
    html = generate_report(root).read_text(encoding="utf-8")
    # The embedded thumbnails remain usable after disconnecting the source media.
    movie.unlink()
    gallery = html.split('<section id="photos"', 1)[1].split('</section>', 1)[0]
    assert re.findall(r'<h3 class="media-group">([^<]+)', gallery) == ["Cell1 · Pipette 01", "Cell1 · Pipette 02"]
    cards = re.findall(r'<figure id="(photo-\d+)">(.*?)</figure>', gallery, re.S)
    assert [key for key, _ in cards] == ["photo-0", "photo-2", "photo-1"]
    playable, corrupt, missing = [body for _, body in cards]
    assert 'href="../clip%20%231.mp4"' in playable and 'class="video-label"' in playable
    jpeg = re.search(r'src="data:image/jpeg;base64,([^"]+)"', playable)[1]
    with Image.open(BytesIO(b64decode(jpeg))) as image:
        red, green, blue = image.convert("RGB").getpixel((0, 0))
        assert red > 220 and green < 30 and blue < 30
    assert 'href="../incomplete.mp4"' in corrupt and "Preview unavailable" in corrupt
    assert "Video file missing" in missing and "<a " not in missing
    for key, _ in cards:
        assert f'href="#{key}"' in html


def test_data_button_generates_selected_experiment(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    ws = Workstation(default_profile(), data_root=tmp_path / "Data", library_dir=tmp_path / "lib")
    other = ExperimentManager(ws.experiment.data_root)
    other.metadata["experiment"]["id"] = "Selected"
    other.save()
    window = MainWindow(ws, QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    opened = []
    monkeypatch.setattr("lda.reports.file_action.register_windows_handler", lambda: None)
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    try:
        window.navigate("data")
        until = time.monotonic() + 5
        while window.data_experiment.findText("Selected") < 0 and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        index = window.data_experiment.findText("Selected")
        assert index >= 0
        window.data_experiment.setCurrentIndex(index)
        window.report_button.click()
        until = time.monotonic() + 5
        while not opened and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert opened == [other.folder().parent / "Reports" / "Selected Report.html"]
        assert "Selected" in opened[0].read_text(encoding="utf-8")
    finally:
        window.close()


def test_archive_logs_twice_and_continue_acquisition(tmp_path):
    from lda.storage.file_notes import NoteTarget, read_file_notes
    from lda.storage.report_files import journal_paths

    exp = ExperimentManager(tmp_path / "Data")
    exp.metadata["experiment"]["id"] = "Tube #1 & 中文"
    exp.save()
    folder = exp.folder()
    target = NoteTarget(folder / "0001-IV #1.tdms", exp.experiment_id, 1)
    target.path.touch()
    old = {"id": "first", "experiment": exp.experiment_id, "pipette": 1, "recording": target.path.name,
           "type": "Note", "description": "early note", "wall_time": "2025-12-01T22:00:00-05:00"}
    legacy = json.dumps(old).encode() + b"\r\n{broken\xff}\r\n"
    (folder / "events.jsonl").write_bytes(legacy)
    run = b'{"run_id":"r1","name":"Older protocol","state":"Done"}\r\n'
    (folder / "protocol_runs.jsonl").write_bytes(run)
    exp.set_file_note(target, "reviewed A")
    exp.log_protocol_run({"run_id": "r2", "name": "New protocol"})
    journal = journal_dir(folder)
    current = (journal / "events.jsonl").read_bytes()
    report = generate_report(folder.parent)
    assert not (folder / "events.jsonl").exists() and not (folder / "protocol_runs.jsonl").exists()
    assert (journal / "events.jsonl").read_bytes() == current
    old_paths = journal_paths(folder, "events.jsonl")
    assert len(old_paths) == 2 and old_paths[0].read_bytes() == legacy
    assert journal_paths(folder, "protocol_runs.jsonl")[0].read_bytes() == run
    text = report.read_text(encoding="utf-8")
    assert 'data-lda-report="1.0"' in text and "Older protocol" in text and "New protocol" in text
    assert 'href="#app"' not in text and 'data-origin="' in text
    assert "第 2 行" in text and "实验事件" in text and "处理事件" in text
    assert read_file_notes(target) == {target.path.name: "reviewed A"}
    exp.set_file_note(target, "reviewed B")
    assert generate_report(folder.parent) == report
    assert journal_paths(folder, "events.jsonl") == old_paths
    assert read_file_notes(target) == {target.path.name: "reviewed B"}


def test_portable_results_and_flat_experiment_directories(tmp_path):
    from urllib.parse import urlencode
    from lda.reports.file_action import report_action

    exp = ExperimentManager(tmp_path)
    exp.set_patterns("{experiment}-{pipette}", "{trial}-{n:03d}")
    folders = []
    for name in ("A #1 & 中文", "B"):
        exp.metadata["experiment"]["id"] = name
        exp.save()
        exp.add_event("Note", f"event for {name}")
        folders.append(exp.report_root())
    root = folders[0]
    out = root / "分析 & 结果.h5"
    out.touch()
    store = root / "Reports/Processing"
    store.mkdir(parents=True)
    (store / "results.json").write_text(json.dumps([{"id":"fixed","kind":"save","origin":"raw.tdms",
        "time":"2026-12-05T07:00:00-05:00", "action":"保存 H5","outputs":["/old-drive/missing.h5"],
        "outputs_rel":[out.name]}]),encoding="utf-8")
    report = generate_report(root)
    text = report.read_text(encoding="utf-8")
    assert "event for A" in text and "event for B" not in text and "fixed" in text
    uri = "lda-report-v1://reveal?" + urlencode(dict(report=report.as_uri(),event="fixed",role="output",index=0))
    assert report_action(uri) == ("reveal", out)
    for copy in (report, tmp_path / "standalone.html", root / "Reports" / "experiment.html"):
        if copy != report:
            copy.write_bytes(report.read_bytes())
        assert report_action("lda-report-v1://open?" + urlencode(dict(report=copy.as_uri()))) == ("open", root)


def test_legacy_headers_curation_and_tiff_discovery(tmp_path):
    import re
    from PIL import Image
    from lda.reports.experiment import stable_id
    from lda.ui.panels.recording_files import RecordingFiles

    root = tmp_path / "Historical"
    pip = root / "P1_old label"
    folder = pip / "Data"
    folder.mkdir(parents=True)
    missing = folder / "0000 electroporation.tdms"
    with TdmsWriter(missing) as writer:
        writer.write_segment([ChannelObject("old", "Untitled", np.arange(8.)),
                              ChannelObject("old", "Untitled 1", np.arange(8.))])
    timed = pip / "0001.tdms"
    channels = {"wf_start_time": np.datetime64("2026-11-18T23:22:14"), "wf_increment": 0.25,
                "unit_string": "Volts"}
    with TdmsWriter(timed) as writer:
        writer.write_segment([RootObject({"04_Electrolyte": "150 mM KCl", "05_pH": "7.3",
                                          "07_Lipid Type": "old lipid", "15_Trial Type": "DT"}),
                              ChannelObject("G", "Voltage", np.arange(8.), channels),
                              ChannelObject("G", "Current", np.arange(8.), channels)])
        writer.write_segment([ChannelObject("G", "Voltage", np.arange(8.)),
                              ChannelObject("G", "Current", np.arange(8.))])
    # Remove part of the second current block and leave a zero-byte NI index beside it.
    with timed.open("rb+") as stream:
        stream.truncate(timed.stat().st_size - 4 * 8)
    timed.with_suffix(".tdms_index").touch()
    for photo in [pip / "Pic/early #1.TIFF", root / "Microscope/Cell1/late.tif"]:
        photo.parent.mkdir(parents=True)
        Image.new("RGB", (15, 10), "blue").save(photo, tiffinfo={
            270: "<OME><Image><AcquisitionDate>2026-11-18T17:00:12</AcquisitionDate></Image></OME>"})
    # One photo exists both in the index and on disk. The index supplies its Cell.
    index = root / "media_index.sqlite"
    register(index, "photo", pip / "Pic/early #1.TIFF", root.name, 1, "indexed cell")
    active = tmp_path / "Active/Pipette-01"
    active.mkdir(parents=True)
    _, _, choices, groups = RecordingFiles._read(type("Catalog", (), {"cache": {}})(),
                                                  active, "Active", root, True)
    assert choices[root] == root.name and {f.path for f in groups[pip]} == {timed, missing}
    report = generate_report(root)
    old = report.read_text(encoding="utf-8")
    assert "共同采样率未确认" in old and "采集起始时间未记录" in old and "单位未记录" in old
    assert "1 kHz" not in old and "0.001 kHz" not in old
    origin = missing.relative_to(root).as_posix()
    correction = {"experiment": root.name, "date": "2026-11-18", "timezone": "America/New_York",
                  "sample_rate_hz": 2, "sample_rate_source": "Lab journal 3",
                  "conditions": {"lipid": {"type": "corrected lipid"}},
                  "pipettes": {"P01": {"peptide": "confirmed peptide", "review_trial": "EP"}},
                  "classifications": [{"origin": origin, "status": "reviewed", "qc": "checked",
                                       "source": "older review"}]}
    sidecar = root / "Reports/curation.json"
    sidecar.write_text(json.dumps(correction), encoding="utf-8")
    new = generate_report(root).read_text(encoding="utf-8")
    assert new == generate_report(root).read_text(encoding="utf-8")
    assert re.search(r'data-draft-key="([^"]+)', old)[1] == re.search(r'data-draft-key="([^"]+)', new)[1]
    assert new.count('<article class="row file') == 2
    assert new.count('data:image/jpeg;base64,') == 2
    for text in ('3.00 s', '12 shared readable samples', '4.00 s', '末段截断', '旁路索引为空',
                 '0.004 kHz', '18:22:14', '文件修改时间', 'Lab journal 3', 'corrected lipid',
                 'confirmed peptide', 'indexed cell', '<h3 class="media-group">Cell1</h3>', '17:00:12-05:00 · OME',
                 '150 mM KCl', 'pH 7.3', 'data-draft="file.f-' + stable_id(origin),
                 'href="#f-' + stable_id(origin), 'id="trace-seed">[]</script>'):
        assert text in new
    assert 'Could not read recording' not in new and '<svg class="spark"' in new
    correction["experiment"] = "Different experiment"
    sidecar.write_text(json.dumps(correction), encoding="utf-8")
    import pytest
    with pytest.raises(ValueError, match="curation.json"):
        generate_report(root)
    assert report.read_text(encoding="utf-8") == new


def test_photo_anchor_survives_an_earlier_photo_and_reexport(tmp_path):
    from PIL import Image

    exp = ExperimentManager(tmp_path)
    exp.save()
    root = exp.folder().parent
    pics = root / "Cell1"
    pics.mkdir()
    from lda.reports.file_action import report_json

    for name in ("later", "earlier"):
        Image.new("RGB", (4, 4)).save(pics / (name + ".tif"))
        page = generate_report(root).read_text(encoding="utf-8")
        ids = report_json(root / "Reports" / (exp.experiment_id + " Report.html"))["photo-index"]
        assert ids["Cell1/later.tif"] == 0
    assert ids["Cell1/earlier.tif"] == 1
    assert 'id="tl-photo-1"' in page


def test_report_timeline_calibrated_results_stage_and_gaps(tmp_path):
    from datetime import datetime, timedelta
    import re

    manager = ExperimentManager(tmp_path)
    manager.metadata["experiment"]["id"] = "Timeline"
    manager.metadata["pipette"].update(bare_resistance_mohm="7.5")
    manager.save()
    folder = manager.folder()
    start = datetime.fromisoformat("2026-11-10T10:00:00-05:00")
    raw = folder / "0001 IV bare.tdms"
    command = np.linspace(-50, 50, 2000)
    markers = [{"kind": "cell", "label": "Cell2", "sample": 1300},
               {"kind": "output_change", "label": "Voltage → 25 mV", "sample": 1400}]
    with TdmsWriter(raw) as writer:
        writer.write_segment([RootObject({"schema": "LDA-Studio/1", "file_status": "completed", "integrity": "ok",
                                          "sample_rate": 1000, "start_sample": 1000, "xe_stage_count": 4,
                                          "trial_type": "IV", "start_time_estimate": start.isoformat(),
                                          "metadata_json": json.dumps({"media": {"cell": "Cell1"}}),
                                          "markers_json": json.dumps(markers)}),
                              ChannelObject("Command", "Voltage", command, {"role": "Command", "physical_unit": "mV"}),
                              ChannelObject("Raw", "Current", command/100, {"physical_unit": "pA", "hw_range": 10.,
                                                                           "scale": 1000., "role": "Current"}),
                              ChannelObject("XE Stage", "Unix time", start.timestamp()+np.arange(4)/10),
                              ChannelObject("XE Stage", "Z", [1., 2., 99., 3.]),
                              ChannelObject("XE Stage", "Status", ["decoded", "decoded", "invalid", "decoded"]),
                              ChannelObject("XE Stage", "Piezo Z", [0., 0., .5, .5])])
    def journal(kind, seconds, description, sample=None, file=None, **extra):
        manager.add_event(kind, description, sample, file, {"wall_time": (start+timedelta(seconds=seconds)).isoformat(), **extra})
    journal("New pipette", -2, "Pipette 01")
    journal("Motor Z changed", .1, "", file=raw.name, previous_um=1., position_um=2.)
    journal("Output changed", .4, "Voltage → 25 mV", 1400, raw.name)
    journal("Cell changed", .3, "Cell1 → Cell2", 1300, raw.name, cell="Cell2")
    journal("Membrane formed", 1802, "observed")
    journal("Note", 3603, "resume")
    ep = folder / "0002 EP.tdms"
    with TdmsWriter(ep) as writer:
        writer.write_segment([RootObject({"schema": "LDA-Studio/1", "file_status": "completed", "sample_rate": 1000,
                                          "trial_type": "EP", "start_time_estimate": (start+timedelta(seconds=3610)).isoformat(),
                                          "markers_json": json.dumps([{"kind": "event", "label": "Membrane breakdown", "sample": 88}])}),
                              ChannelObject("Raw", "Voltage", np.full(100, -215.), {"physical_unit": "mV", "role":"Voltage"}),
                              ChannelObject("Command", "Cmd", np.full(100, -220.), {"physical_unit": "mV"})])
    html = generate_report(folder.parent).read_text()
    rail = html.split('<div id="experiment-panel"', 1)[1].split('</ol>', 1)[0]
    for value in ("100 MΩ", "裸管 R", "Vcmd -50…50 mV", "标记击穿", "-215 mV", "Vcmd -220 mV",
                  "1 → 2 µm", "2 → 3 µm", "0 → 0.5 µm", "Cell1 → Cell2", "Voltage → 25 mV"):
        assert value in rail
    for value in ("1 → 2 µm", "Voltage → 25 mV", "Cell1 → Cell2", "记录间隔"):
        assert rail.count(value) == 1
    assert "30 min 1 s" in rail and "99 µm" not in rail
    assert "7.5 MΩ" in html and "I–V 线性拟合" in html
    assert all('id="'+target+'"' in html for target in re.findall(r'class="experiment-line" href="#([^"]+)"',rail))


def test_ep_staircase_threshold_is_distinct_from_marked_breakdown(tmp_path):
    from lda.reports.observations import ep_threshold
    from lda.storage.tdms_reader import RecordingFile

    for name, command, steady, expected in (
        ("negative", [0, -50, -100, 0], [0, -50, -1400, 0], "-100 mV"),
        ("subthreshold", [0, 50, 100], [0, 100, 200], "below"),
        ("leaking", [0, 50, 100], [1700, 1800, 1900], None),
        ("cycle", [0, 50, -50], [0, 1700, 1800], None),
        ("clipped", [0, 50, 100], [0, 100, 10000], None),
    ):
        path = tmp_path / (name+".tdms")
        with TdmsWriter(path) as writer:
            writer.write_segment([RootObject({"schema": "LDA-Studio/1", "sample_rate": 1000}),
                                  ChannelObject("Command", "Cmd", np.repeat(command, 50), {"physical_unit": "mV"}),
                                  ChannelObject("Raw", "Current", np.repeat(steady, 50)/1000,
                                                {"physical_unit": "pA", "scale": 1000., "hw_range": 10.})])
        with RecordingFile(path) as rec:
            assert ep_threshold(rec, rec.channel("Command/Cmd"), rec.channel("Raw/Current")) == expected


def test_estimates_follow_recording_identity_and_keep_repeats():
    from lda.reports.layout import estimate_tables
    from lda.reports.timeline import measurement_groups, pipette_facts

    def file(key, trial="IV", filename="IV site", **facts):
        return dict(id=key, trial=trial, filename=filename, observations=facts, estimate=key)

    files = [file("bare", filename="IV bare", resistance="6 MΩ"),
             file("formed1", after_formation=True, resistance="2 GΩ"),
             file("formed2", membrane="有膜", resistance="2 GΩ"),
             file("unknown", resistance="7 GΩ"),
             file("ep", "EP", marked_bv="-210 mV", ep_threshold="-220 mV"),
             file("below", "EP", ep_threshold="below")]
    pips = [dict(id="p1", label="P01", info={}, files=files),
            dict(id="p2", label="P02", info={}, files=[file("other", filename="IV bare", resistance="7 MΩ")])]
    measurements = {p["id"]: measurement_groups(p["files"]) for p in pips}
    _, measured, resistances = pipette_facts(pips[0], [], [], [], [], measurements["p1"])
    assert len(resistances) == 2 and "6 MΩ" in resistances[0] and "2 GΩ" in resistances[1]
    assert "-210 mV" in " ".join(measured) and "-220 mV" in " ".join(measured)
    summary, detail = estimate_tables(pips, measurements, {}, "").split('<details class="estimate-files">')
    assert summary.count(">2 GΩ</a>") == 2
    assert summary.count('href="#ep"') == 2 and 'href="#below"' in summary
    assert 'href="#unknown"' not in summary and 'href="#unknown"' in detail
    assert summary.index('href="#formed1"') < summary.index('href="#formed2"') < summary.index('href="#p2"')
    assert 'href="#other"' in summary.split('href="#p2"')[1]
    pips[0]["info"].update(estimates=["7.7 GΩ"], resistance=4)
    _, _, curated = pipette_facts(pips[0], ["成膜后电阻"], [], [], [], measurements["p1"])
    assert len(curated) == 2 and "7.7 GΩ" in curated[0] and "4 MΩ" in curated[1]
    assert " ".join(curated).count("成膜后电阻") == 1
    mixed = estimate_tables(pips, measurements, {"estimate_columns": ["最高电阻"]}, "")
    assert "最高电阻" in mixed and "7.7 GΩ" in mixed and 'href="#other"' in mixed


def test_motor_bursts_keep_every_update_and_stop_at_intervening_events():
    from datetime import datetime, timedelta
    from lda.reports.timeline import Entry, render_event_rows

    def event(second, target="f1", kind="Motor Z changed", cell="A"):
        t = datetime(2026, 12, 7) + timedelta(seconds=second)
        value = f"{second} → {second+1} µm"
        return Entry(t, target, "事件", value, pip="P01", cell=cell, explicit=kind, position=value), t

    entries = [event(0), event(1), event(2, kind="Membrane formed"), event(3), event(8),
               event(14), event(15, "f2"), event(16, "f2", cell="B")]
    rows = render_event_rows(entries, {})
    assert len(rows) == 6 and sum('class="motor-burst"' in row for row in rows) == 2
    assert 'Motor Z ×2 · 0 → 2 µm' in rows[0] and rows[2].count('class="experiment-line motor-line"') == 2
    assert sum(row.count('<li class="event-row"') for row in rows) == len(entries)


def test_formed_membrane_resistance_stops_at_cell_or_rupture():
    from lda.reports.observations import link_formation_markers

    def iv(second, cell):
        return dict(trial="IV", stamp=second, initial_cell=cell, duration=4, observations={"resistance":"2 GΩ"})
    files = [iv(1, "Cell1"), iv(7, "Cell1"), iv(16, "Cell1"), iv(21, "Cell1"), iv(32, "Cell2")]
    events = [dict(kind=kind, stamp=t, pip="P01", text="") for t, kind in
              [(5, "Membrane formed"), (18, "Membrane breakdown"), (30, "Membrane formed")]]
    link_formation_markers([dict(label="P01", files=files)], events)
    assert [bool(f["observations"].get("after_formation")) for f in files] == [False, True, False, False, False]


def test_cross_platform_reexport_keeps_notebook_root_saves_and_old_url(tmp_path):
    from urllib.parse import urlencode
    from lda.reports.file_action import report_action, report_json

    exp = ExperimentManager(tmp_path)
    exp.metadata["experiment"]["id"] = "Archive"
    exp.save()
    root = exp.report_root()
    old = root / "Reports/experiment.html"
    old.parent.mkdir(exist_ok=True)
    # An earlier formal report may be the last remaining copy of the saved-output journal.
    event = {"id": "prior-save", "kind": "save", "outputs": ["a.h5", "b.h5"],
             "origin": "P1/Data/raw.tdms", "time": "2025-07-15T20:14:22-04:00"}
    archive = "/Volumes/T7/Archive" if root.drive else "D:/Experiment/Archive"
    old.write_text('<html data-lda-report="1.0"><script type="application/json" id="report-root">'
                   + json.dumps(archive) + '</script><script type="application/json" id="trace-seed">'
                   + json.dumps([event]) + '</script></html>', encoding="utf-8")
    for _ in range(2):
        formal = generate_report(root)
        assert formal.read_bytes() == old.read_bytes()
        data = report_json(old)
        assert data["report-root"] == archive and data["trace-seed"] == [event]
    copy = tmp_path / "Detached.html"
    copy.write_bytes(old.read_bytes())
    uri = "lda-report-v1://open?" + urlencode({"report": copy.as_uri()})
    assert report_action(uri) == ("open", root)
    (root / "b.h5").touch()
    reveal = "lda-report-v1://reveal?" + urlencode(dict(report=copy.as_uri(), event="prior-save", role="output", index=1))
    assert report_action(reveal) == ("reveal", root / "b.h5")


def test_locked_named_report_keeps_both_previous_files(tmp_path, monkeypatch):
    import pytest
    from lda.reports.experiment import publish_html

    named = tmp_path / "Experiment Report.html"
    legacy = tmp_path / "experiment.html"
    named.write_bytes(b"previous named")
    legacy.write_bytes(b"previous archive")
    replace = Path.replace

    def fail_on_named(path, target):
        if target == named:
            raise PermissionError("report locked")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", fail_on_named)
    with pytest.raises(PermissionError):
        publish_html(named, "new", legacy)
    assert named.read_bytes() == b"previous named"
    assert legacy.read_bytes() == b"previous archive"
