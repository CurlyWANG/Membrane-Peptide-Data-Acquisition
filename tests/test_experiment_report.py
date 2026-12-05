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
    for item in ("E &amp; 1", "&lt;现场记录&gt;", "IV%20%231.tdms", "模拟采集", "pA", "<svg",
                 "Aborted", "未关联录制", "%2B150.csv", "data:image/jpeg;base64,", "lost.mp4", "文件缺失", "第 3 行"):
        assert item in text
    assert text.count("人工观察") == 3  # observation list, linked file note and timeline; one event ID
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
        assert opened == [other.folder().parent / "Reports" / "experiment.html"]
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
    assert report_action("lda-report-v1://open?" + urlencode(dict(report=report.as_uri()))) == ("open", root)
