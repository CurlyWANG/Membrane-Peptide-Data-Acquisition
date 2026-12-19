"""Portable media and TDMS lookup. Paths are relative to the experiment media index."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path


def relative(path, base):
    try:
        return Path(os.path.relpath(path, base)).as_posix()
    except ValueError:  # Different Windows volumes
        return str(Path(path).absolute())


def register(index, kind, path, experiment, pipette, cell, start=None, end=None):
    index = Path(index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(index)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS files (
            experiment TEXT, pipette INTEGER, cell TEXT, kind TEXT, path TEXT,
            start_time REAL, end_time REAL, PRIMARY KEY (experiment,pipette,cell,kind,path))""")
        db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?)",
                   (experiment, pipette, cell, kind, relative(path, index.parent), start, end))


def register_session(session):
    import json
    md = json.loads(session.writer.root_props["metadata_json"])
    group = md.get("media")
    if not group or session.start_sample is None:
        return
    index = session.path.parent / group["index"]
    changes = [(session.start_sample, group["cell"])]
    changes.extend((m["sample"], m["label"]) for m in session.markers
                   if m["kind"] == "cell" and m["sample"] is not None)
    paths = session.series.paths if session.series else [session.path]
    for n, path in enumerate(paths):
        if not path.is_file():
            continue
        first = session.start_sample + (n * session.series.samples if session.series else 0)
        last = session.end_sample if session.end_sample is not None else session.next_expected
        if last is None:
            continue
        if session.series:
            last = min(last, first + session.series.samples)
        cell = changes[0][1]
        cells = set()
        for sample, name in changes:
            if sample <= first:
                cell = name
            elif sample < last:
                cells.add(name)
        cells.add(cell)
        def wall(sample):
            if session.first_wall is not None:
                return session.first_wall + (sample - session.start_sample) / session.rate
        for name in cells:
            register(index, "tdms", path, group["experiment"], group["pipette"], name, wall(first), wall(last))


def relocate_recordings(index, experiment, pipette, old, new):
    """Update reverse TDMS lookups only. The media directory and TDMS headers stay put."""
    if not index.is_file():
        return
    with closing(sqlite3.connect(index)) as db, db:
        rows = db.execute("SELECT rowid, path FROM files WHERE kind='tdms' AND experiment=? AND pipette=?",
                          (experiment, pipette)).fetchall()
        for rowid, path in rows:
            source = Path(os.path.normpath(index.parent / path))
            if source.parent == old.absolute():
                db.execute("UPDATE files SET path=? WHERE rowid=?", (relative(new / source.name, index.parent), rowid))
