"""LDA entry point.

    python main.py                 # last used hardware profile (Simulation on first start)
    python main.py --simulation    # force the Simulation profile for this session
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import gc
import json
import logging
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    from lda import APP_NAME, paths
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("--simulation", action="store_true", help="use the Simulation profile for this session")
    ap.add_argument("--profile", type=Path, help="hardware profile JSON to load")
    args = ap.parse_args(argv)

    log_path = paths.setup_logging()
    log = logging.getLogger("lda")

    # Errors nobody caught (in a Qt slot, a timer or a worker thread) go to the log file, not only
    # to a console window that may already be closed.
    def uncaught(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
        else:
            log.critical("Uncaught exception", exc_info=(exc_type, exc, tb))

    def uncaught_in_thread(args):
        if args.exc_type is not SystemExit:
            log.critical("Uncaught exception in thread %s", args.thread.name if args.thread else "?",
                         exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = uncaught
    threading.excepthook = uncaught_in_thread

    from PySide6.QtCore import QSettings, Qt, QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    import pyqtgraph as pg

    if sys.platform == "win32":
        import ctypes
        shell = ctypes.WinDLL("shell32")
        shell.SetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.c_wchar_p]
        # Keep the identity associated with existing pinned taskbar shortcuts.
        if shell.SetCurrentProcessExplicitAppUserModelID("LDA.Studio.Acquisition") != 0:
            log.warning("Windows could not set the %s taskbar identity", APP_NAME)

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(ROOT / "lda" / "ui" / "assets" / "lda-studio.ico")))
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    pg.setConfigOptions(antialias=False, useOpenGL=False)

    from lda.core.workstation import RecordOptions, Workstation
    from lda.hardware.config import HardwareProfile, default_profile, migrate_channel_names
    from lda.ui.main_window import MainWindow

    settings = QSettings(str(paths.config_dir() / "settings.ini"), QSettings.IniFormat)

    profile = None
    current = paths.hardware_dir() / "current.json"
    source = args.profile or (current if current.exists() else None)
    if source and not args.simulation:
        try:
            profile = HardwareProfile.load(source)
        except Exception as exc:
            log.error("Could not load hardware profile %s: %s", source, exc)
    if profile is None:
        profile = default_profile("simulated")
    migrate_channel_names(profile)
    # alpha.3 colours: blue voltage, purple current (only if the user never changed them)
    for c in profile.channels:
        new = {"#2563A8": "#1F5FC8", "#C2410C": "#8E35CF"}.get(c.color.upper()) if c.role in ("Voltage", "Current") else None
        if new:
            c.color = new
    profile.save(current)

    key = "sim" if profile.simulated else "real"
    data_root = Path(settings.value(f"data/root_{key}") or paths.default_data_root(profile.simulated))
    ws = Workstation(profile, data_root=data_root, library_dir=paths.protocols_dir())
    try:
        state = json.loads(settings.value("experiment/state") or "{}")
        root_for_mode = ws.experiment.data_root
        ws.experiment.restore(state)
        ws.experiment.data_root = root_for_mode
        ws.experiment.simulated = profile.simulated
        ws.trial_type = settings.value("experiment/trial_type") or ws.trial_type
        opts = json.loads(settings.value("recording/options") or "{}")
        ws.record_options = RecordOptions(**{k: v for k, v in opts.items() if k in RecordOptions.__dataclass_fields__})
    except Exception as exc:
        log.warning("Could not restore previous session: %s", exc)
    examples = ROOT / "examples" / "protocols"
    ws.library.install_examples(examples)
    if not settings.value("library/membrane_voltage_installed", False, type=bool):
        ws.library.install_examples(examples / "membrane_voltage", empty_only=False)
        settings.setValue("library/membrane_voltage_installed", True)

    win = MainWindow(ws, settings)
    win.show()
    from lda.version import build_info
    b = build_info()
    log.info("%s %s started (commit %s from %s, modified: %s, describe: %s; log: %s)", APP_NAME, b["version"],
             b["commit"], b["source"], "unknown" if b["dirty"] is None else b["dirty"], b["describe"] or "-", log_path)
    from lda.hang_watchdog import HangWatchdog

    def progress():
        acq = ws.acquisition
        stats = acq.stats
        session = ws.recording.last_session
        writer = session.writer if session else None
        return (f"AI={acq.next_index} AO_submitted={stats.get('ao_submitted')} "
                f"AO_generated={stats.get('ao_generated')} monitoring={ws.monitoring} "
                f"TDMS={writer.path.name if writer else '-'} TDMS_samples={writer.samples if writer else 0}")

    with ExitStack() as stack:
        from lda.diagnostics import gc_monitor
        gc_monitor.install()
        stack.callback(gc_monitor.uninstall)
        stack.callback(gc_monitor.flush)
        path = log_path.with_name(f"{log_path.stem}-hang-{os.getpid()}.log")
        try:
            watcher = stack.enter_context(HangWatchdog(path, progress))
        except OSError:
            log.exception("Could not open hang diagnostics %s", path)
        else:
            heartbeat = QTimer(app, interval=250, timeout=watcher.heartbeat)
            heartbeat.start()
            stack.callback(heartbeat.stop)
            log.info("UI hang diagnostics: %s", path)
        try:
            code = app.exec()
        finally:
            # An exception escaping exec() can bypass aboutToQuit.
            win.dispose_microscope()
            # exec() has now delivered deferred deletions from closeEvent.
            gc.collect()
    # Mark a normal return and drain the queued log. A missing marker alone
    # cannot identify the cause of an interruption. Check the hang log for stacks.
    paths.shutdown_logging(exit_code=code)
    return code


if __name__ == "__main__":
    sys.exit(main())
