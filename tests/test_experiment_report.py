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
    events = folder / "events.jsonl"
    events.write_bytes(events.read_bytes() * 2 + b'{broken line}\n')
    psd = folder / "PSD" / tdms.stem
    psd.mkdir(parents=True)
    (psd / "+150.csv").write_text("frequency_Hz,PSD_pA^2_per_Hz\n")
    (psd / "groups.json").write_text(json.dumps({"source": tdms.name, "channel": "ai_im", "groups": [
        {"voltage_mV": 150, "duration_s": 10, "file": "+150.csv"}]}))
    originals = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    result = generate_report(root)
    text = result.read_text()
    for item in ("E &amp; 1", "&lt;现场记录&gt;", "IV%20%231.tdms", "模拟采集", "pA", "<svg",
                 "Aborted", "未关联录制", "%2B150.csv", "data:image/jpeg;base64,", "lost.mp4", "文件缺失", "第 3 行"):
        assert item in text
    assert text.count("人工观察") == 3  # observation list, linked file note and timeline; one event ID
    assert "other-exp.jpg" not in text
    assert generate_report(root) == result
    assert all(p.read_bytes() == data for p, data in originals.items())


def test_partial_file_and_unavailable_media_do_not_hide_other_records(tmp_path):
    exp = ExperimentManager(tmp_path)
    exp.save()
    folder = exp.folder()
    (folder / "damaged.tdms").write_bytes(b"invalid")
    exp.add_event("Note", "still available", extra={"media_index": "../absent/media_index.sqlite"})
    report = generate_report(folder.parent).read_text()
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
        assert "Selected" in opened[0].read_text()
    finally:
        window.close()
