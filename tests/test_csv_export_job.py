"""CSV export: one formatter, byte-identical to the format of 4.2.0-alpha.21."""
import io
import json

import numpy as np
import pytest

from lda.storage.tdms_reader import ExportCancelled, RecordingFile
from tools.dev.data_page_samples import write_recording


def alpha21_csv(rec, path, refs, start, end, chunk=500_000):
    """The alpha.21 export loop, kept verbatim as the reference for the file format."""
    end = min([end] + [r.length for r in refs])
    formats = ["%.15g"] + ["%.9g"] * len(refs)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("time_s," + ",".join(f"{r.name} ({r.unit})" for r in refs) + "\n")
        for s in range(start, end, chunk):
            e = min(end, s + chunk)
            cols = [rec.session_samples(s, e) / rec.rate] + [rec.read(r, s, e) for r in refs]
            np.savetxt(fh, np.column_stack(cols), delimiter=",", fmt=formats)


def make(tmp_path, kind="plain", count=2500):
    extra = {}
    if kind == "gap":
        extra = dict(start_sample=10_000_000, end_sample=10_000_000 + count + 300,
                     gaps_json=json.dumps([[10_000_700, 300]]))
    elif kind == "calibration":
        extra = dict(calibration_json=json.dumps([[None, {"Current": [1000., 0.]}], [1200, {"Current": [500., 2.]}]]))
    rng = np.random.default_rng(3)
    return write_recording(tmp_path / f"{kind}.tdms", np.repeat([0., 50.], count // 2),
                           rng.normal(0, 123.456, count), **extra)


@pytest.mark.parametrize("kind", ["plain", "gap", "calibration"])
@pytest.mark.parametrize(("start", "end"), [(0, 2500), (0, 9999), (311, 1777), (699, 1201), (40, 40)])
def test_bytes_identical_to_export_csv(tmp_path, kind, start, end):
    old, new = tmp_path / "old.csv", tmp_path / "new.csv"
    with RecordingFile(make(tmp_path, kind)) as rec:
        alpha21_csv(rec, old, rec.channels, start, end)
        rows = rec.export_csv(new, rec.channels, start, end)
        assert new.read_bytes() == old.read_bytes()
        assert rows == len(old.read_bytes().splitlines()) - 1
        for chunk in (1, 97, 700, 500_000):
            with open(new, "w", encoding="utf-8", newline="") as fh:
                assert rec.write_csv(fh, rec.channels, start, end, chunk=chunk) == rows
            assert new.read_bytes() == old.read_bytes(), f"chunk {chunk}"


def test_write_csv_reports_progress_and_stops_between_chunks(tmp_path):
    seen = []
    with RecordingFile(make(tmp_path)) as rec:
        rec.write_csv(io.StringIO(), rec.channels, 0, 2500, chunk=1000, progress=lambda *a: seen.append(a))
        assert seen == [(1000, 2500), (2000, 2500), (2500, 2500)]
        seen.clear()
        with pytest.raises(ExportCancelled):
            rec.write_csv(io.StringIO(), rec.channels, 0, 2500, chunk=1000,
                          should_stop=lambda: bool(seen), progress=lambda *a: seen.append(a))
    assert seen == [(1000, 2500)]
