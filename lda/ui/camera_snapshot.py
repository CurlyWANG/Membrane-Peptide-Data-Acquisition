"""Save a retained CameraFeed frame without accessing the device or UI."""
import json
import sqlite3
from datetime import datetime

from PIL import Image

from ..hardware.cameras.folder_watch import photo_stem, reserve_photo


def save_snapshot(ws, frame, info, context, folder, stamp):
    """Worker entry point. The caller publishes the returned event on the UI thread."""
    step = info.get("gain_step", info.get("gain"))
    metadata = dict(source="camera-direct", exposure_ms=info.get("exposure_ms"),
                    exposure_display=info.get("exposure_display"), gain=step, gain_step=step,
                    gain_display=info.get("gain_display"), contrast=info.get("contrast"),
                    frame_number=frame.number, arrival_ns=frame.arrival_ns,
                    frame_arrival=datetime.fromtimestamp(stamp).astimezone().isoformat(timespec="milliseconds"))
    # Only the backend supplies a confirmed factor. NIS estimates are UI-only.
    if info.get("gain_multiplier") is not None and metadata["gain_display"]:
        metadata["gain_multiplier"] = info["gain_multiplier"]
    image = Image.fromarray(frame.pixels)
    dest, out = reserve_photo(folder, photo_stem(context[4]), ".tif")
    try:
        with out:
            image.save(out, format="TIFF", tiffinfo={270: json.dumps(metadata)})
        stat = dest.stat()
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    metadata.update(image_file=str(dest), signature=[stat.st_size, stat.st_mtime],
                    timestamp_source="frame arrival (not camera exposure time)")
    try:
        return ws.media_event("photo", dest, context[:3], f"Cell{context[3]}", context[5],
                              stamp, stamp, metadata, publish=False)
    except sqlite3.Error:
        dest.unlink(missing_ok=True)
        raise
