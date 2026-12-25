"""LDA acquisition, devices and data workspace."""
from __future__ import annotations

import gc
import html
import math
import ipaddress
import json
import logging
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QFont, QFontMetrics, QIcon, QKeySequence, QTextDocumentFragment
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (QMenu, QCheckBox, QGridLayout, QApplication, QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTabWidget, QToolButton,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, __version__, diagnostics, paths
from ..core.models import ProtocolState
from ..core.workstation import WorkstationError
from ..hardware.sicm_link import CAPTURE_PERIODS, SicmLink
from ..hardware.xe_stage import StageTrace
from ..hardware.simulated_daq import SimModel
from ..reports.experiment import generate_report
from ..storage.file_notes import ACQUISITION_NOTE, is_legacy_file_note
from .bridge import BusBridge
from .camera_controls import STATUS_TEMPLATE, reserved_width, tabular
from .dialogs.data_viewer import DataViewer
from .dialogs.export_dialog import ExportDialog, blocked
from .dialogs.hardware_dialog import HardwareDialog
from .dialogs.metadata_dialog import MetadataDialog
from .dialogs.settings_dialog import SettingsDialog
from .panels.data_browser import DataBrowser
from .panels.event_log import EventLogPanel
from .panels.file_resistance import FileResistance
from .panels.measurements import MeasurementsPanel
from .panels.microscope import MicroscopePanel
from .panels.psd import PsdTab
from .panels.recording_files import RecordingFiles
from .panels.quick_control import QuickControl
from .panels.session_bar import SessionBar
from .panels.tabs import BuilderTab, LibraryTab, MetadataTab, RecordingTab
from .theme import Theme, icon
from .widgets.common import Card, ComboBox, ControlTile, OutputValueLabel, StateButton, caption, file_label, fmt_bytes, fmt_duration, vsep
from .widgets.plot_area import ABBR, PlotArea, release_plot_menus

log = logging.getLogger(__name__)

RATES = [10_000, 20_000, 25_000, 50_000, 100_000]
WINDOWS = [1, 2, 5, 10, 20, 30]
RECORD_WIDTH = (145, 260)       # Next file / Record button: width at the lab resolution, and in a wider window
MARKED_EVENTS = {"Protocol started", "Protocol completed", "Protocol aborted", "Recording started",
                 "Recording stopped", "Hardware error", "Stop all", "Image captured"}


RUN_TIP = "Run the protocol in the Protocol Builder; the arrow lists saved protocols"
UNNAMED_RUN_TIP = "Name and save the protocol in the Protocol Builder, or pick a saved protocol from the list"
DOT_PIXELS = 15


def _dot(color: str, text: str) -> str:
    return f"<span style='color:{color}; font-size:{DOT_PIXELS}px'>●</span>&nbsp;{text}"


UNSAVED_PROFILE = ("{settings} in use for this session, but not saved to the hardware profile file. "
                   "Unless a later change is saved, LDA starts with the settings in that file next time.\n\n"
                   "{problem}")


class MainWindow(QMainWindow):
    def __init__(self, ws, settings: QSettings, persist_profile: bool = True):
        super().__init__()
        self.ws = ws
        self.settings = settings
        self.persist_profile = persist_profile
        self._save_problem_shown = False
        self.capture_ms = settings.value("sicm/capture_ms", 200, type=int)
        self.panel_ms = settings.value("ui/panel_ms", 200, type=int)
        if self.capture_ms not in CAPTURE_PERIODS:
            self.capture_ms = 200
        if self.panel_ms not in (500, 200, 100, 50):
            self.panel_ms = 200
        self.theme = Theme(settings.value("ui/theme", "light"))
        self.theme.apply(QApplication.instance())
        from ..version import version_string
        self.setWindowTitle(f"{APP_NAME} {version_string()} — Electrophysiology Acquisition Workstation")
        self.resize(1680, 980)
        self._error_shown = ""
        if ws.sim_model is None:
            ws.sim_model = SimModel()
        self.bridge = BusBridge(ws.bus, self)
        self.bridge.event.connect(self._on_event)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_nav())
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_experiment_page())
        self.devices = self._build_devices()
        device_scroll = QScrollArea()
        device_scroll.setWidgetResizable(True)
        device_scroll.setFrameShape(QFrame.NoFrame)
        device_scroll.setWidget(self.devices)
        self.stack.addWidget(device_scroll)
        self.viewer = DataViewer(self.theme, embedded=True, notes=self.ws,
                                 acquiring=lambda: self.ws.monitoring or not self.ws.recording.idle)
        self.data_page = QSplitter(Qt.Horizontal)
        self.data_files = DataBrowser(self.theme)
        self.data_files.file_selected.connect(self.open_in_viewer)
        self.viewer.note_done.connect(self.data_files.setFocus)
        self.viewer.message.connect(lambda text: self.statusBar().showMessage(text, 15000))
        file_card = Card("Files")
        self.data_experiment = ComboBox()
        self.data_experiment.setAccessibleName("Browse experiment")
        self.data_experiment.activated.connect(lambda _: self._refresh_data_files())
        chooser = QHBoxLayout()
        chooser.addWidget(self.data_experiment, 1)
        chooser.addWidget(QPushButton("Open other…", clicked=self.open_viewer_dialog))
        file_card.body.addLayout(chooser)
        self.report_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Experiment-report")
        self.report_future = None
        self.report_button = QPushButton("Report", clicked=self._generate_report)
        self.report_button.setToolTip("Export experiment report\n"
                                      "Report 1.0 and event logs go to the selected experiment’s Reports folder")
        self.export_dialog = None
        self.export_button = QPushButton("Back up…", clicked=self._export)
        file_card._hl.addWidget(self.report_button)
        file_card._hl.addWidget(self.export_button)
        self.data_filter = QLineEdit(placeholderText="Search name, note or condition…")
        self.data_filter.setClearButtonEnabled(True)
        self.data_filter.textChanged.connect(self.data_files.set_filter)
        file_card.body.addWidget(self.data_filter)
        file_card.body.addWidget(self.data_files, 1)
        self.data_page.addWidget(file_card)
        self.data_page.addWidget(self.viewer)
        self.data_page.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.data_page.setStretchFactor(1, 1)
        self.data_page.setSizes([300, 1220])
        self.stack.addWidget(self.data_page)
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.file_catalog = RecordingFiles(self)
        self.file_resistance = FileResistance(self, lambda: not ws.recording.idle or ws.recording.active is not None,
                                              self.data_files.shown_folders)
        self.file_resistance.ready.connect(self.data_files.set_resistance)
        self.ws.experiment.before_rename = self._release_folder
        self._reopen_view = None
        self._auto_open = False
        self.file_catalog.ready.connect(self._show_recording_files)
        self.recording_tab.files_requested.connect(self._refresh_data_files)
        self._build_statusbar()
        self._build_menus()
        if settings.value("sicm/auto", False, type=bool):
            self._start_sicm(settings.value("sicm/address", ""))
        self._apply_profile_to_ui()

        geo = settings.value("ui/geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        for sp, key in ((self.vsplit, "ui/v3/vsplit"), (self.hsplit, "ui/v3/hsplit"), (self.rsplit, "ui/v3/rsplit_two_panels")):
            st = settings.value(key)
            if st is not None:
                sp.restoreState(st)

        self.plot_timer = QTimer(self, interval=50, timeout=self.plots.refresh)
        self.plot_timer.start()
        self.ui_timer = QTimer(self, interval=self.panel_ms, timeout=self._update_ui)
        self.ui_timer.start()
        self.poll_timer = QTimer(self, interval=100, timeout=self.ws.poll)
        self.poll_timer.start()
        self._update_ui()
        self.next_resource_log = 0
        self.diagnostic_timer = QTimer(self, interval=1000, timeout=self._diagnostics)
        self._diagnostics()
        self.diagnostic_timer.start()
        app = QApplication.instance()
        app.aboutToQuit.connect(self.dispose_microscope)
        app.screenAdded.connect(self._screen_added)
        app.screenRemoved.connect(self._screen_removed)
        app.primaryScreenChanged.connect(self._primary_changed)
        for screen in app.screens():
            self._watch_screen(screen)

    def _diagnostics(self):
        diagnostics.gc_monitor.flush()
        now = time.monotonic()
        if now >= self.next_resource_log:
            self.next_resource_log = now + 600
            memory, collections, threads = diagnostics.resource_snapshot()
            usage = " ".join(f"{key}={size}B" for key, size in memory.items())
            log.info("Resource usage: events=%d table_rows=%d %s gc_collections=%s threads=%d allocated_blocks=%d",
                     len(self.ws.experiment.events), self.events.table.rowCount(),
                     usage or "memory=n/a", collections, threads, sys.getallocatedblocks())

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange:
            if bool(event.oldState() & Qt.WindowMinimized) != self.isMinimized():
                log.info("Main window %s", "minimized" if self.isMinimized() else "restored")
        super().changeEvent(event)

    @staticmethod
    def _screen_log(reason, screen):
        if screen is None:
            log.info("Screen %s: none", reason)
        else:
            log.info("Screen %s: name=%s geometry=%s dpi=%.1f", reason, screen.name(),
                     screen.geometry().getRect(), screen.logicalDotsPerInch())

    def _watch_screen(self, screen):
        screen.geometryChanged.connect(self._geometry_changed)
        screen.logicalDotsPerInchChanged.connect(self._dpi_changed)

    def _geometry_changed(self, rect):
        self._screen_log("geometry changed", self.sender())

    def _dpi_changed(self, dpi):
        self._screen_log("DPI changed", self.sender())

    def _screen_added(self, screen):
        self._watch_screen(screen)
        self._screen_log("added", screen)

    def _screen_removed(self, screen):
        self._screen_log("removed", screen)

    def _primary_changed(self, screen):
        self._screen_log("primary changed", screen)

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, "_initial_screen_fit", False):
            self._initial_screen_fit = True
            QTimer.singleShot(0, self._fit_initial_window)

    def _fit_initial_window(self):
        # Window decorations are known after show; respect the current screen's
        # usable area, including when restoring geometry from a larger monitor.
        available = self.screen().availableGeometry()
        decorations = self.frameGeometry().size() - self.size()
        self.resize(self.size().boundedTo(available.size() - decorations))
        frame = self.frameGeometry()
        x = max(available.left(), min(frame.left(), available.right() - frame.width() + 1))
        y = max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1))
        self.move(x, y)

    # ==================================================================
    # Construction
    # ==================================================================
    def _build_topbar(self):
        t = self.theme
        bar = QWidget(objectName="topBar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(10, 3, 0, 3)
        lay.setSpacing(0)

        def live_caption():
            label = QLabel(objectName="caption")
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            label.setTextFormat(Qt.RichText)
            return label

        def big(text, kind, color, name="big", checkable=False, tip="", labels=()):
            b = StateButton(text, labels=labels, objectName=name, checkable=checkable)
            b.setIcon(icon(kind, color))
            b.setToolTip(tip)
            b.setMinimumHeight(30)
            return b

        self.monitor_b = big("Monitor", "play", t["ok"], "monitor", True,
                             "Start/stop reading the inputs (F5). Monitoring never creates files.", labels=("Monitoring",))
        self.monitor_b.clicked.connect(self.toggle_monitoring)
        self.record_b = big("Record", "record", t["rec"], "record", True,
                            "Start/stop saving the inputs to a new TDMS file (F9). Output is not affected.", labels=("Recording",))
        self.record_b.clicked.connect(self.toggle_recording)
        self.stop_b = big("Stop", "stop", t["muted"], tip="Stop all (F12): stop the protocol, end the recording, "
                                                          "set outputs to safe values and disarm. Monitoring continues.")
        self.stop_b.clicked.connect(self.stop_all)
        self.zero_b = big("Zero Output", "wave", t["accent"], tip="Set every armed output to 0 now")
        self.zero_b.clicked.connect(self.zero_output)
        self.run_b = QToolButton(objectName="bar")
        self.run_b.setText("Run Protocol")
        self.run_b.setIcon(icon("play", t["accent"]))
        self.run_b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.run_b.setPopupMode(QToolButton.MenuButtonPopup)
        self.run_b.setMinimumHeight(30)
        self.run_b.setToolTip(RUN_TIP)
        self.run_b.clicked.connect(self.run_builder_protocol)
        from PySide6.QtWidgets import QMenu
        self.run_menu = QMenu(self.run_b)
        self.run_menu.aboutToShow.connect(self._fill_run_menu)
        self.run_b.setMenu(self.run_menu)
        self.stopp_b = big("Stop Protocol", "stop", t["muted"], tip="Stop the running protocol")
        self.stopp_b.clicked.connect(self.ws.stop_protocol)
        self.protocol_status = ""           # state text for the microscope window; pill_proto names the protocol
        self._shown_protocol = None
        self.pill_mon, self.pill_rec, self.pill_proto = live_caption(), live_caption(), live_caption()
        self.ao_caption = caption("Output")
        self.ao_value = OutputValueLabel(objectName="aoValue")
        self.arm_b = StateButton("Arm", labels=("Armed",), objectName="arm", checkable=True)
        self.arm_b.setIcon(icon("bolt", t["armed"]))
        self.arm_b.setToolTip("Outputs stay at their safe values until armed. Disarming returns them to safe "
                              "values and stops any protocol.")
        self.arm_b.clicked.connect(self.toggle_arm)
        # One segmented control: Inputs › Output (+ Zero) › Protocol › Recording.
        self.seg_group = QFrame(objectName="segGroup")
        self.seg_group.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        group = QHBoxLayout(self.seg_group)
        group.setContentsMargins(0, 0, 0, 0)
        group.setSpacing(0)
        tiles = []

        def segment(label, control, tint):
            if tiles:
                line = QFrame(objectName="segDivider")
                line.setFixedWidth(1)
                group.addWidget(line)
            tile = ControlTile(control, tint)     # pointer feedback in the button's own colour
            tile.setAttribute(Qt.WA_StyledBackground, True)
            column = QVBoxLayout(tile)
            column.setContentsMargins(4, 4, 4, 4)
            column.setSpacing(0)
            if label is not None:
                label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                column.addWidget(label)
            column.addWidget(control)
            group.addWidget(tile)
            tiles.append(tile)
            return tile

        for b in (self.monitor_b, self.arm_b, self.record_b, self.zero_b, self.run_b, self.stopp_b):
            b.setIconSize(QSize(12, 12))
        for b in (self.monitor_b, self.arm_b, self.zero_b):
            # Each button keeps its reserved width; a changing caption above it must not resize it.
            b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.input_tile = segment(self.pill_mon, self.monitor_b, t["ok"])
        self.output_tile = segment(self.ao_caption, self.arm_b, t["armed"])
        self.zero_b.setText("Zero")
        self.zero_b._labels = ("Zero",)
        self.zero_b.setObjectName("zero")
        self.zero_b.setIcon(QIcon())
        self.zero_b.setMinimumHeight(0)
        self.zero_tile = segment(None, self.zero_b, t["armed"])
        self.zero_tile.layout().setContentsMargins(4, 4, 6, 4)
        self.ao_value.setParent(self.arm_b)
        self.ao_value.hide()
        self.protocol_actions = QStackedWidget()
        self.protocol_actions.addWidget(self.run_b)
        self.protocol_actions.addWidget(self.stopp_b)
        self.protocol_tile = segment(self.pill_proto, self.protocol_actions, t["accent"])
        self.record_tile = segment(self.pill_rec, self.record_b, t["rec"])
        tiles[0].setProperty("edge", "first")
        tiles[-1].setProperty("edge", "last")
        lay.addWidget(self.seg_group)
        self.record_b.setFixedWidth(RECORD_WIDTH[0])
        self.record_b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.rate_combo = ComboBox()
        self.win_combo = ComboBox()
        for value in RATES:
            self.rate_combo.addItem(f"{value:,} S/s", value)
        for value in WINDOWS:
            self.win_combo.addItem(f"{value} s", value)
        lay.addSpacing(5)
        line = QFrame(objectName="segDivider")
        line.setFixedSize(1, 34)
        lay.addWidget(line, 0, Qt.AlignVCenter)
        lay.addSpacing(4)
        self.session.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay.addWidget(self.session, 1)
        lay.addStretch()
        self.stop_b.setText("Stop all  F12")
        self.stop_b.setIcon(icon("stop", "#ffffff"))
        self.stop_b.setObjectName("stopAll")
        self.rate_combo.activated.connect(self._rate_changed)
        self.win_combo.setCurrentIndex(WINDOWS.index(int(self.settings.value("ui/window", 10))))
        self.win_combo.currentIndexChanged.connect(self._window_changed)
        return bar

    def _build_nav(self):
        t = self.theme
        nav = QWidget(objectName="navBar")
        lay = QHBoxLayout(nav)
        lay.setContentsMargins(8, 2, 8, 2)
        self.main_menu = QMenu(nav)
        menu = QToolButton()
        menu.setAccessibleName("Main menu")
        menu.setIcon(icon("menu", t["text"]))
        menu.setPopupMode(QToolButton.InstantPopup)
        menu.setMenu(self.main_menu)
        lay.addWidget(menu)
        brand = QSvgWidget(str(Path(__file__).with_name("assets") / "lda-studio.svg"))
        brand.setAccessibleName(APP_NAME)
        brand.setFixedSize(26, 26)
        lay.addWidget(brand)
        nav.setMinimumHeight(40)
        self.nav_group = QButtonGroup(self)
        self.nav = {}
        for key, text, kind in (("exp", "Experiment", "home"), ("hw", "Devices", "chip"), ("data", "Data", "db")):
            button = QToolButton(objectName="nav", text=text, checkable=True)
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            button.setIcon(icon(kind, t["accent"]))
            button.clicked.connect(lambda checked=False, page=key: self.navigate(page))
            self.nav_group.addButton(button)
            self.nav[key] = button
            lay.addWidget(button)
        self.nav["exp"].setChecked(True)
        lay.addStretch()
        self.workspace_title = QLabel(objectName="muted")
        lay.addWidget(self.workspace_title)
        self.page_status = QLabel(textFormat=Qt.RichText)
        self.page_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.page_stop = QPushButton("Stop all  F12", objectName="stopAll", clicked=self.stop_all)
        self.page_stop.setFocusPolicy(Qt.TabFocus)  # taking the focus would save a note before stopping
        for widget in (self.page_status, self.page_stop):
            lay.addWidget(widget, 1 if widget is self.page_status else 0)
            widget.hide()
        return nav

    def _build_experiment_page(self):
        t, ws = self.theme, self.ws
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(6)
        recent = json.loads(self.settings.value("experiment/recent") or "[]")
        self.session = SessionBar(ws, t, recent)
        self.session.note_error.connect(lambda message: self.statusBar().showMessage(message))
        self.session.experiment_changed.connect(self._experiment_changed)
        strip = QWidget(objectName="stripCard")
        strip.setAttribute(Qt.WA_StyledBackground, True)
        controls = QHBoxLayout(strip)
        controls.setContentsMargins(4, 4, 6, 4)
        controls.setSpacing(8)
        self.control_scroll = QScrollArea()
        self.control_scroll.setWidgetResizable(True)
        self.control_scroll.setFrameShape(QFrame.NoFrame)
        bar = self._build_topbar()
        self.control_scroll.setWidget(bar)
        self.control_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        bar.ensurePolished()      # style sheet paddings decide the tile heights
        self.control_scroll.setFixedHeight(bar.sizeHint().height() + 6)
        self.control_scroll.setStyleSheet("QScrollBar:horizontal { height: 6px; }")
        self.control_scroll.viewport().installEventFilter(self)     # refit the Next file button on resize
        controls.addWidget(self.control_scroll, 1)
        self.stop_b.setMinimumHeight(42)
        self.stop_b.setIconSize(QSize(12, 12))
        controls.addWidget(self.stop_b)
        lay.addWidget(strip)

        self.plots = PlotArea(ws, t)
        self.plots.set_window(self.win_combo.currentData())
        plot_card = QFrame(objectName="card")
        pl = QVBoxLayout(plot_card)
        pl.setContentsMargins(4, 2, 4, 4)
        self.psd_tab = PsdTab(ws, t, self.settings)
        self.plots.toolbar.addWidget(self.win_combo)
        self.plot_split = QSplitter(Qt.Horizontal)
        self.plot_split.addWidget(self.plots.gw)
        self.plot_split.addWidget(self.psd_tab)
        self.plot_split.setChildrenCollapsible(False)
        self.plots.layout().addWidget(self.plot_split, 1)
        self.psd_b = QCheckBox("Show PSD beside Live")
        self.plots.toolbar.insertWidget(1, self.psd_b)
        self.psd_full = QPushButton("PSD", checkable=True, objectName="seg")
        self.plots.live_b.group().addButton(self.psd_full)
        self.plots.live_b.parentWidget().layout().addWidget(self.psd_full)
        self.psd_full.toggled.connect(self._show_spectrum)
        self.psd_b.toggled.connect(self._show_spectrum)
        self.psd_tab.hide()
        self.plot_split.setSizes([610, 310])
        pl.addWidget(self.plots)
        self.measure = MeasurementsPanel(ws, t)
        self.measure.setMinimumWidth(230)
        self.microscope = MicroscopePanel(ws, t, self.settings)
        self.large_view = None
        self.microscope.enlarge.connect(self.open_microscope)
        self.microscope.notice.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.events = EventLogPanel(ws, t)
        self.rsplit = QSplitter(Qt.Vertical)
        self.rsplit.addWidget(self.microscope)
        self.rsplit.addWidget(self.events)
        self.rsplit.setSizes([198, 116])
        self.rsplit.setChildrenCollapsible(False)
        self.hsplit = QSplitter(Qt.Horizontal)
        for w in (plot_card, self.measure, self.rsplit):
            self.hsplit.addWidget(w)
        self.hsplit.setChildrenCollapsible(False)
        self.hsplit.setStretchFactor(0, 1)
        self.hsplit.setSizes([980, 250, 343])
        self.hsplit.setHandleWidth(8)

        self.tabs = QTabWidget(objectName="bottomTabs")
        self.quick = QuickControl(ws, t, self.settings)
        self.builder = BuilderTab(ws, t)
        self.library_tab = LibraryTab(ws, t)
        self.library_tab.open_in_builder.connect(self._open_in_builder)
        self.library_tab.run_protocol.connect(self._run_saved)
        self.builder.stored.connect(self.library_tab.refresh)
        self.quick.by_key["cycle"].stored.connect(self.library_tab.refresh)
        self.library_tab.refreshed.connect(self.builder.refresh_names)
        self.recording_tab = RecordingTab(ws, t)
        self.recording_tab.open_file.connect(self.open_in_viewer)
        self.metadata_tab = MetadataTab(ws, t)
        self.metadata_tab.saved.connect(self._experiment_changed)
        self.metadata_tab.custom_requested.connect(self.edit_metadata)
        self.protocol_page = QSplitter(Qt.Horizontal)
        self.protocol_page.addWidget(self.library_tab)
        self.protocol_page.addWidget(self.builder)
        self.protocol_page.setSizes([350, 1150])
        for w, name in ((self.quick, "Quick Control"), (self.protocol_page, "Protocols"), (self.recording_tab, "Recording"),
                        (self.metadata_tab, "Metadata")):
            self.tabs.addTab(w, name)
        panels = QToolButton(text="Panels", objectName="flat")
        panels.setPopupMode(QToolButton.InstantPopup)
        panels.setToolTip("Show or hide Quick Control panels")
        panels.setMenu(self.quick.panels_menu(panels))
        self.panel_nav = QWidget()
        jump = QHBoxLayout(self.panel_nav)
        jump.setContentsMargins(0, 0, 4, 0)
        self.quick.add_jump_buttons(jump)
        jump.addWidget(panels)
        self.tab_tools = QStackedWidget()
        self.tab_tools.addWidget(self.panel_nav)
        self.tab_tools.addWidget(self.metadata_tab.actions)
        self.tabs.setCornerWidget(self.tab_tools)
        self.tabs.currentChanged.connect(self._tab_changed)

        self.vsplit = QSplitter(Qt.Vertical)
        self.vsplit.addWidget(self.hsplit)
        self.vsplit.addWidget(self.tabs)
        self.vsplit.setStretchFactor(0, 1)
        self.vsplit.setStretchFactor(1, 0)
        self.vsplit.setSizes([318, 354])
        self.vsplit.setHandleWidth(8)
        self.vsplit.setChildrenCollapsible(False)
        self.experiment_scroll = QScrollArea()
        self.experiment_scroll.setWidgetResizable(True)
        self.experiment_scroll.setFrameShape(QFrame.NoFrame)
        self.experiment_scroll.setWidget(self.vsplit)
        lay.addWidget(self.experiment_scroll, 1)
        return page

    def _show_spectrum(self):
        full = self.psd_full.isChecked()
        self.plots.gw.setVisible(not full)
        self.psd_tab.setVisible(full or self.psd_b.isChecked())
        self.psd_b.setEnabled(not full)
        if full:
            self.plots.empty.hide()

    def _build_devices(self):
        from ..hardware.config import AXOPATCH_ALPHAS, AXOPATCH_BETAS, AXOPATCH_FILTERS_KHZ
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(8, 6, 8, 8)
        column.setSpacing(8)
        heading = QHBoxLayout()
        heading.addWidget(QLabel("Devices", objectName="pageTitle"))
        heading.addStretch()
        heading.addWidget(caption("Stop monitoring to change sampling rate or channel mapping."))
        column.addLayout(heading)
        grid = QGridLayout()
        grid.setSpacing(8)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        column.addLayout(grid)
        column.addStretch(1)
        daq = Card("NI DAQ")
        self.daq_summary = QLabel(objectName="muted")
        daq_columns = QHBoxLayout()
        daq_form = QVBoxLayout()
        daq_form.addWidget(self.daq_summary)
        daq_form.addSpacing(6)
        daq_form.addWidget(caption("Sampling rate"))
        daq_form.addWidget(self.rate_combo)
        self.rate_combo.setMaximumWidth(200)
        daq_form.addStretch()
        daq_columns.addLayout(daq_form, 2)
        daq_columns.addWidget(self.measure.raw_card, 3)
        daq.body.addLayout(daq_columns)
        self.hardware_button = QPushButton("Hardware profile and channels…", clicked=self.configure_hardware)
        self.hardware_button.setToolTip("Stop monitoring to change the sampling rate, channels or amplifier wiring")
        hw_row = QHBoxLayout()
        hw_row.addWidget(self.hardware_button)
        hw_row.addStretch()
        daq.body.addLayout(hw_row)
        daq.body.addStretch()
        grid.addWidget(daq, 0, 0)
        amplifier = Card("Amplifier · manual settings")
        self.amp_summary = QLabel(objectName="trialStatus")
        amplifier.body.addWidget(self.amp_summary)
        self.amp_controls = {}
        amp_grid = QGridLayout()
        amp_grid.setHorizontalSpacing(10)
        amp_grid.setVerticalSpacing(6)
        amp_grid.setColumnStretch(3, 1)
        amplifier.body.addSpacing(4)
        amplifier.body.addLayout(amp_grid)
        for r, (key, title, values) in enumerate((("alpha", "Gain α", AXOPATCH_ALPHAS), ("beta", "β (config)", AXOPATCH_BETAS),
                                                  ("filter_khz", "Filter", AXOPATCH_FILTERS_KHZ))):
            name_label = QLabel(title, objectName="muted")
            name_label.setMinimumWidth(96)
            amp_grid.addWidget(name_label, r, 0)
            combo = ComboBox()
            for value in values:
                combo.addItem(f"{value:g} kHz" if key == "filter_khz" else f"{value:g}", float(value))
            combo.activated.connect(lambda index, name=key, box=combo: self._set_amp(name, box.itemData(index)))
            combo.setMinimumWidth(150)
            amp_grid.addWidget(combo, r, 1)
            amp_grid.addWidget(caption("front-panel switch · applies while recording" if key != "beta"
                                       else "headstage configuration"), r, 2)
            self.amp_controls[key] = combo
            if key in ("alpha", "filter_khz"):
                if key == "alpha":
                    strip = QWidget(objectName="ampStrip")
                    strip.setAttribute(Qt.WA_StyledBackground, True)
                    strip_lay = QVBoxLayout(strip)
                    strip_lay.setContentsMargins(8, 5, 8, 6)
                    strip_lay.setSpacing(3)
                    head = QHBoxLayout()
                    head.addWidget(caption(f"{self.ws.profile.amplifier.model} · gain and filter"))
                    head.addStretch()
                    strip_lay.addLayout(head)
                    compact = QHBoxLayout()
                    compact.setSpacing(6)
                    strip_lay.addLayout(compact)
                    self.measure.mv.body.addWidget(strip)
                    self.quick_amp = {}
                label = QLabel("α" if key == "alpha" else "Filter", objectName="muted")
                compact.addWidget(label)
                mirror = ComboBox()
                for value in values:
                    mirror.addItem(f"{value:g}" if key == "alpha" else f"{value:g} kHz", float(value))
                mirror.setToolTip("Applies immediately, also while recording; the change is marked in the file.")
                mirror.activated.connect(lambda index, name=key, box=mirror: self._set_amp(name, box.itemData(index)))
                label.setBuddy(mirror)
                compact.addWidget(mirror, 1)
                self.quick_amp[key] = mirror
        amplifier.body.addStretch()
        grid.addWidget(amplifier, 0, 1)
        stage = Card("SICM · XE Z stage")
        self.capture_rate = ComboBox()
        for ms in CAPTURE_PERIODS:
            self.capture_rate.addItem(f"{1000/ms:g} Hz", ms)
        self.capture_rate.setCurrentIndex(self.capture_rate.findData(self.capture_ms))
        self.capture_rate.activated.connect(lambda index: self._set_capture_period(self.capture_rate.itemData(index)))
        connect = QHBoxLayout()
        self.find_stage_button = QPushButton("Find on network", objectName="primary")
        self.find_stage_button.clicked.connect(lambda: self.sicm_action.trigger())
        connect.addWidget(self.find_stage_button)
        self.stage_ip_button = QPushButton("Connect by IP…")
        self.stage_ip_button.clicked.connect(lambda: self.sicm_ip.trigger())
        connect.addWidget(self.stage_ip_button)
        connect.addStretch()
        stage.body.addLayout(connect)
        rate_row = QHBoxLayout()
        rate_row.addWidget(QLabel("Position capture", objectName="muted"))
        self.capture_rate.setMinimumWidth(150)
        rate_row.addWidget(self.capture_rate)
        rate_row.addStretch()
        stage.body.addLayout(rate_row)
        self.stage_menu_button = QToolButton()
        stage.body.addWidget(self.stage_menu_button)
        stage.body.addWidget(self.measure.sicm_timing)
        stage.body.addStretch()
        grid.addWidget(stage, 1, 0)
        camera = Card("Microscope")
        button = QToolButton()
        button.setPopupMode(QToolButton.InstantPopup)
        button.setIcon(self.microscope.device_menu.icon())
        button.setMenu(self.microscope.device_menu.menu())
        button.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        button.setText("Live preview area and photo options…")
        button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.camera_source = QLineEdit(readOnly=True, placeholderText="Choose the save folder used by NIS-Elements")
        self.camera_archive = QLineEdit(readOnly=True)
        for title, field in (("NIS save folder", self.camera_source), ("Media archive", self.camera_archive)):
            row = QHBoxLayout()
            row.addWidget(caption(title))
            row.addWidget(field, 1)
            if field is self.camera_source:
                row.addWidget(QPushButton("Change…", clicked=self.microscope.choose_folder))
            camera.body.addLayout(row)
        camera.body.addWidget(button)
        imports = QHBoxLayout()
        imports.addWidget(QPushButton("Import newest", clicked=self.microscope.import_latest))
        imports.addWidget(QPushButton("Import file…", clicked=self.microscope.import_file))
        camera.body.addLayout(imports)
        folder = QToolButton()
        folder.setDefaultAction(self.microscope.folder_action)
        folder.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        folder.setFixedSize(folder.sizeHint().expandedTo(QSize(148, 30)))
        camera.body.addWidget(folder)
        camera.body.addStretch()
        grid.addWidget(camera, 1, 1)
        return page

    def _set_amp(self, name, value):
        self.ws.set_amplifier(**{name: value})
        self.amp_controls[name].setCurrentIndex(self.amp_controls[name].findData(value))
        if name in self.quick_amp:
            self.quick_amp[name].setCurrentIndex(self.quick_amp[name].findData(value))
        self.metadata_tab.configure_amplifier(self.ws.profile.amplifier)
        self.plots.rebuild(self.ws.profile)
        self.psd_tab.last_key = None
        self.measure.update_values()
        self._report_save_problem(self._save_profile())

    def _save_profile(self) -> str:
        """Save the profile, except a simulated one that only stands in for this session.

        A real profile can only come from the hardware dialog in such a session. Once the user
        has confirmed one there, later changes are saved as in a normal session.

        Return why the file could not be written, or "". The caller refreshes the window before
        it shows this: the settings are in use either way.
        """
        if self.ws.profile.simulated and not self.persist_profile:
            return ""
        self.persist_profile = True
        try:
            self.ws.profile.save(paths.hardware_dir() / "current.json")
        except OSError as exc:
            log.error("%s", exc, exc_info=True)
            return str(exc)
        self._save_problem_shown = False
        return ""

    def _report_save_problem(self, problem: str) -> None:
        """Explain a failed save once; repeats go to the status bar until a save succeeds."""
        if not problem:
            return
        if self._save_problem_shown:
            self.statusBar().showMessage(problem, 15000)
            return
        self._save_problem_shown = True
        self._error("Hardware profile not saved", UNSAVED_PROFILE.format(
            settings="The new hardware settings are", problem=problem))

    def report_unsaved_startup_profile(self, problem: str) -> None:
        self._error("Hardware profile not saved", UNSAVED_PROFILE.format(
            settings="The hardware settings that were read at startup are", problem=problem))

    def _build_statusbar(self):
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.st = {}
        for key in ("hw", "amp", "camera", "rate", "buf", "drop", "disk"):
            lab = QLabel()
            lab.setTextFormat(Qt.RichText)
            self.st[key] = lab
            if key in ("buf", "drop", "disk"):
                sb.addPermanentWidget(lab)
            else:
                sb.addWidget(lab)
        camera = self.st["camera"]
        camera.setTextFormat(Qt.PlainText)
        tabular(camera)
        camera.setFixedWidth(reserved_width(camera, "Camera · " + STATUS_TEMPLATE) + 20)
        self.stage_label = QLabel()
        sb.addWidget(self.stage_label)
        self.file_version = QLabel()
        sb.addPermanentWidget(self.file_version)
        # Always visible while a microscope video is recording (a forgotten video once ran for an hour).
        self.video_label = QLabel(objectName="videoRecording")
        self.video_label.setStyleSheet(f"QLabel#videoRecording {{ color: white; background: {self.theme['rec']};"
                                       " border-radius: 4px; padding: 1px 8px; font-weight: 600; }")
        self.video_label.setToolTip("A microscope video is recording. Stop it from the Microscope panel.")
        self.video_label.hide()
        sb.addPermanentWidget(self.video_label)
        tabular(self.video_label)
        self.video_label.setAlignment(Qt.AlignCenter)
        self.video_label.setFixedWidth(reserved_width(self.video_label, "● Video 5999:59") + 18)
        # Always visible while event-log entries are waiting for an unreachable data folder.
        self.journal_label = QLabel(objectName="journalUnsaved")
        self.journal_label.setStyleSheet(f"QLabel#journalUnsaved {{ color: white; background: {self.theme['rec']};"
                                         " border-radius: 4px; padding: 1px 8px; font-weight: 600; }")
        self.journal_label.hide()
        sb.addPermanentWidget(self.journal_label)
        # A permanent label: a temporary message would hide the hardware states on the left.
        self.saturation_label = QLabel(objectName="inputSaturated")
        self.saturation_label.setStyleSheet(f"color: {self.theme['rec']}; font-weight: 600;")
        self.saturation_label.setToolTip("The input signal is at the limit of its range, so its value is not reliable.")
        self.saturation_label.hide()
        sb.addPermanentWidget(self.saturation_label)

    def _update_video_label(self):
        elapsed = self.microscope.video_elapsed
        self.video_label.setVisible(elapsed is not None)
        if elapsed is not None:
            m, sec = divmod(int(elapsed), 60)
            self.video_label.setText(f"● Video {m:02d}:{sec:02d}")

    def _build_menus(self):
        mb = self.main_menu
        mb.setMinimumWidth(260)

        def section(title):
            heading = mb.addAction(title.upper())
            heading.setEnabled(False)

        self._shortcut("F5", self.toggle_monitoring_key)
        self.snapshot_action = self._shortcut("F7", self.microscope.snapshot)
        self.microscope.changed.connect(self._sync_snapshot)
        self._sync_snapshot()
        self._shortcut("F8", self.toggle_microscope)
        self._shortcut("F9", self.toggle_recording_key)
        self._shortcut("F12", self.stop_all)
        section("Data")
        m = mb
        m.addAction("Open data file…", self.open_viewer_dialog, QKeySequence.Open)
        m.addAction("Show data folder", self._open_data_folder)
        m.addSeparator()
        m.addAction("Quit", self.close, QKeySequence.Quit)
        section("Experiment")
        m.addAction("Custom metadata fields…", self.edit_metadata)
        m.addAction("New pipette", lambda: self.session.pip.setValue(self.ws.experiment.pipette + 1))
        m.addAction("Add event…", self.events._custom)
        section("Acquisition")
        m.addAction("Start/stop monitoring\tF5", self.toggle_monitoring_key)
        m.addAction("Start/stop recording\tF9", self.toggle_recording_key)
        m.addAction("Arm / disarm output", lambda: (self.arm_b.toggle(), self.toggle_arm()))
        m.addAction("Zero output", self.zero_output)
        m.addAction("Stop all\tF12", self.stop_all)
        m.addSeparator()
        stage = QMenu("SICM connection", self.stage_menu_button)
        gear = self.stage_menu_button
        gear.setText("Connection options…")
        gear.setToolButtonStyle(Qt.ToolButtonTextOnly)
        gear.setPopupMode(QToolButton.InstantPopup)
        gear.setMenu(stage)
        self.sicm_ip = stage.addAction("Connect by IP…", self._connect_sicm_ip)
        self.sicm_action = stage.addAction("Find and connect to SICM", self._find_sicm)
        launch = stage.addAction("Start XE reader on this PC…", self._launch_stage)
        launch.setEnabled(sys.platform == "win32")
        self.stage_connect = stage.addAction("Connect to trace.csv…", self._connect_stage)
        self.stage_disconnect = stage.addAction("Disconnect", self._disconnect_stage)
        section("View")
        m = mb.addMenu("Side panels")
        for text, w in (("Measured Values / Statistics", self.measure), ("Microscope", self.microscope),
                        ("Event Log", self.events)):
            a = m.addAction(text)
            a.setCheckable(True)
            a.setChecked(True)
            a.toggled.connect(w.setVisible)
        m = mb
        qm = m.addMenu("Quick Control panels")
        qm.aboutToShow.connect(lambda: self.quick.fill_menu(qm))
        m.addSeparator()
        m.addAction("Reset layout", self._reset_layout)
        section("Tools")
        m = mb
        self.sim_menu = m.addMenu("Simulation")
        self.act_pores = self.sim_menu.addAction("Simulated pore activity")
        self.act_pores.setCheckable(True)
        self.act_pores.setChecked(True)
        self.act_pores.toggled.connect(lambda on: setattr(self.ws.sim_model, "pores", on))
        self.sim_menu.addAction("Inject a DAQ error", self._inject_error)
        m.addAction("Settings…", self.open_settings)
        m.addAction("Open log folder", self._open_log_folder)
        mb.addSeparator()
        m.addAction(f"About {APP_NAME}", self._about)

    def _find_sicm(self):
        self._start_sicm("")

    def _connect_sicm_ip(self):
        value, ok = QInputDialog.getText(self, "Connect to SICM", "SICM reader IPv4 address",
                                         text=self.settings.value("sicm/last_address", ""))
        if not ok:
            return
        try:
            address = str(ipaddress.IPv4Address(value.strip()))
        except ValueError:
            QMessageBox.warning(self, "SICM", "Enter a valid IPv4 address.")
            return
        self._start_sicm(address)

    def _start_sicm(self, address):
        recorder = self.ws.recording
        if recorder.active or not recorder.idle:
            return
        self._disconnect_stage()
        recorder.stage_trace = SicmLink(address or "255.255.255.255", period_ms=self.capture_ms)
        self.settings.setValue("sicm/address", address)
        if address:
            self.settings.setValue("sicm/last_address", address)
        self.settings.setValue("sicm/auto", True)

    def _launch_stage(self):
        script = Path(__file__).resolve().parents[2] / "tools" / "xe_stage_preview.ps1"
        try:
            if not script.is_file():
                raise FileNotFoundError(script)
            subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                              "-File", str(script), "-Network"], creationflags=subprocess.CREATE_NEW_CONSOLE)
        except OSError as exc:
            QMessageBox.warning(self, "XE Z Stage", str(exc))

    def _connect_stage(self):
        path, _ = QFileDialog.getOpenFileName(self, "Connect to the running XE reader",
                                               self.settings.value("xe_stage/folder", str(Path.home())),
                                               "XE stage trace (trace.csv)")
        if path and self.ws.recording.idle and not self.ws.recording.active:
            self._disconnect_stage()
            self.ws.recording.stage_trace = StageTrace(path)
            self.settings.setValue("xe_stage/folder", str(Path(path).parent.parent))

    def _disconnect_stage(self):
        self.ws.flush_stage_events()
        self.settings.setValue("sicm/auto", False)
        trace = self.ws.recording.stage_trace
        self.ws.recording.stage_trace = None
        if trace:
            trace.close()

    def toggle_microscope(self):
        view = self.large_view
        if view and view.isVisible() and not view.isMinimized() and view.isActiveWindow():
            view.close_view("F8")
        else:
            self.open_microscope()

    def open_microscope(self):
        if self.microscope.shutting_down or not self.microscope.direct:
            return
        if self.large_view is None:
            from .microscope_window import MicroscopeWindow
            self.large_view = MicroscopeWindow(self)
        self.large_view.open_view()

    def _shortcut(self, key, fn):
        a = QAction(self)
        a.setShortcut(QKeySequence(key))
        a.setShortcutContext(Qt.ApplicationShortcut)
        a.triggered.connect(fn)
        self.addAction(a)
        return a

    def _sync_snapshot(self):
        self.snapshot_action.setEnabled(self.microscope.snapshot_button.isEnabled())

    # ==================================================================
    # Navigation
    # ==================================================================
    def navigate(self, key):
        if key == "settings":
            self.open_settings()
            return
        if key != "data" and self.stack.currentWidget() is self.data_page \
                and not self.viewer.flush_note(partial(self.navigate, key)):
            self.nav["data"].setChecked(True)
            return
        if key == "proto":
            self.tabs.setCurrentWidget(self.protocol_page)
            self.library_tab.refresh()
            key = "exp"
        self.stack.setCurrentIndex({"exp": 0, "hw": 1, "data": 2}[key])
        self.nav[key].setChecked(True)
        self.workspace_title.setVisible(key == "exp")
        self.page_status.setVisible(key != "exp")
        self.page_stop.setVisible(key != "exp")
        if key == "data":
            # Only on entering the page, and only until something was opened: later refreshes never switch files.
            self._auto_open = self.viewer.path is None and self._reopen_view is None
            self._refresh_data_files()
            self.data_files.setFocus()          # the arrow keys change files at once

    def _refresh_data_files(self):
        exp = self.ws.experiment
        browse = self.stack.currentWidget() is self.data_page
        root = self.data_experiment.currentData() if browse else None
        self.file_catalog.load(exp.folder(), exp.experiment_id, Path(root) if root else None, browse, exp.report_root())

    def _export_busy(self):
        return self.export_dialog is not None and self.export_dialog.future is not None

    def _export(self):
        if blocked(self):
            return
        if self.export_dialog is None:
            self.export_dialog = ExportDialog(self)
            self.export_dialog.finished.connect(self._export_closed)
            self.export_dialog.show()
        self.export_dialog.raise_()
        self.export_dialog.activateWindow()

    def _export_closed(self):
        self.export_dialog.deleteLater()
        self.export_dialog = None

    def _generate_report(self):
        if self.report_future is not None or self._export_busy():
            return
        exp = self.ws.experiment
        selected = self.data_experiment.currentData()
        root = Path(selected) if selected else exp.report_root()
        name = self.data_experiment.currentText() if selected else exp.experiment_id
        self.report_button.setEnabled(False)
        self.report_button.setText("Exporting…")
        self.report_future = self.report_worker.submit(generate_report, root, media_index=exp.media_index(name),
                                                     experiment_name=name)

    def _finish_report(self):
        if self.report_future is None or not self.report_future.done():
            return
        job, self.report_future = self.report_future, None
        self.report_button.setEnabled(True)
        self.report_button.setText("Report")
        try:
            path = job.result()
        except Exception as exc:
            QMessageBox.warning(self, "Experiment report", str(exc))
            return
        if sys.platform == "win32":
            from ..reports.file_action import register_windows_handler
            try:
                register_windows_handler()
            except OSError as exc:
                QMessageBox.warning(self, "Experiment report", f"Report saved. File selection in Explorer is unavailable.\n{exc}")
        self.statusBar().showMessage(f"Report saved · {path}", 15000)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.information(self, "Experiment report", f"Open the saved report:\n{path}")

    def _show_recording_files(self, result):
        current, root, experiments, groups = result
        if current != self.ws.experiment.folder():
            return
        if current in groups:
            self.recording_tab.display_files(groups[current])
        if self.stack.currentWidget() is not self.data_page:
            return
        self.data_experiment.clear()
        for folder, name in sorted(experiments.items(), key=lambda pair: str(pair[1])):
            self.data_experiment.addItem(str(name), str(folder))
        self.data_experiment.setCurrentIndex(self.data_experiment.findData(str(root)))
        listed = [(folder, rows) for folder, rows in groups.items()
                  if folder != current or self.ws.experiment.report_root() == root]
        active = self.ws.recording.active
        recording = active.path if active else None
        shown, files = str(self.viewer.path), self.data_files
        missing = files.root == root and (shown in files.rows or self.viewer.missing)
        files.resistance = self.file_resistance.request([row for _, rows in listed for row in rows])
        files.show_files(root, listed, self.viewer.path, recording)
        self.viewer.refresh_summary(files.rows.get(shown), recording, missing and shown not in files.rows)
        auto, self._auto_open = self._auto_open, False
        if auto and self.viewer.path is None and root == self.ws.experiment.report_root():
            finished = [row for _, rows in listed for row in rows
                        if row.path != recording and getattr(row, "status", "").startswith("completed")]
            if finished:
                self.open_in_viewer(max(finished, key=lambda row: row.modified).path)

    def _tab_changed(self, _i):
        self.tab_tools.setVisible(self.tabs.currentWidget() in (self.quick, self.metadata_tab))
        self.tab_tools.setCurrentWidget(self.metadata_tab.actions if self.tabs.currentWidget() is self.metadata_tab else self.panel_nav)
        if self.tabs.currentWidget() is self.recording_tab:
            self.recording_tab.refresh_files()
        if self.tabs.currentWidget() is self.metadata_tab:
            self.metadata_tab.load()

    def open_in_viewer(self, path: Path):
        if self.stack.currentWidget() is not self.data_page:
            self.navigate("data")
        path = Path(path)
        if path != self.viewer.path and not self.viewer.flush_note(partial(self.open_in_viewer, path)):
            self.data_files.select(self.viewer.path)
            return
        self.data_files.reveal(path)
        active = self.ws.recording.active
        self.viewer.recording = active.path if active else None
        self.viewer.open(path, self.data_files.rows.get(str(path)))

    def open_viewer_dialog(self):
        self.navigate("data")
        if not self.viewer.flush_note(self.open_viewer_dialog):
            return
        waiting, self._auto_open = self._auto_open, False       # nothing opens behind the dialog
        self.viewer.open_dialog(self.data_files.rows)
        self.data_files.select(self.viewer.path)
        if waiting and self.viewer.path is None:
            self._auto_open = True
            self._refresh_data_files()

    # ==================================================================
    # Actions
    # ==================================================================
    def _error(self, title, text):
        QMessageBox.warning(self, title, text)

    def toggle_monitoring_key(self):
        self.toggle_monitoring(not self.ws.monitoring)

    def _active_acquisition_details(self):
        ws = self.ws
        rec = ws.recording.active
        run = ws.protocols.run
        details = []
        if rec is not None:
            details.append(f"TDMS recording ({rec.owner}, {rec.status}): {rec.name}")
        if run is not None and run.state.active:
            details.append(f"Protocol ({run.state.value}): {run.protocol.name}")
        if details:
            logging.getLogger(__name__).info("Stop requested at AI sample %d, AO written %d, armed=%s: %s",
                                             ws.sample_index, ws.acquisition.stats.get("ao_submitted", 0), ws.output.armed,
                                             " | ".join(details))
        return "\n".join(details)

    def toggle_monitoring(self, on):
        if on and self._export_busy():
            self.monitor_b.setChecked(False)
            self.statusBar().showMessage("Finish or cancel export first.", 3000)
            return
        try:
            if on:
                self.ws.start_monitoring()
                self.plots.rebuild(self.ws.profile)
            else:
                details = self._active_acquisition_details()
                if details:
                    if QMessageBox.question(self, "Stop monitoring",
                                            f"{details}\n\nStop monitoring and return outputs to safe values?") \
                            != QMessageBox.Yes:
                        self._update_ui()
                        return
                QApplication.setOverrideCursor(Qt.WaitCursor)
                try:
                    self.ws.stop_monitoring("user")
                finally:
                    QApplication.restoreOverrideCursor()
                elapsed = self.microscope.video_elapsed
                if elapsed is not None and QMessageBox.question(
                        self, "Microscope video",
                        f"The microscope video {self.microscope.movie.path.name} is still recording "
                        f"({int(elapsed) // 60:02d}:{int(elapsed) % 60:02d}).\n\nStop and save it now?") == QMessageBox.Yes:
                    self.microscope.finish_movie("Monitoring stopped")
        except WorkstationError as exc:
            self._error("Monitoring", str(exc))
        self._update_ui()

    def toggle_recording_key(self):
        self.toggle_recording(self.ws.recording.active is None)

    def toggle_recording(self, on):
        try:
            if on:
                active = self.ws.recording.active
                if active is None or active.owner == "protocol":
                    self.ws.start_recording()
            else:
                self.ws.stop_recording()
        except WorkstationError as exc:
            self._error("Recording", str(exc))
        self.session.update_next()
        self._update_ui()

    def toggle_arm(self, *_):
        try:
            self.ws.arm_output(self.arm_b.isChecked())
        except WorkstationError as exc:
            self._error("Output", str(exc))
        self._update_ui()

    def stop_all(self):
        self.ws.stop_all()
        self._update_ui()

    def zero_output(self):
        problems = self.ws.zero_outputs()
        if problems:
            self.statusBar().showMessage("; ".join(problems), 6000)

    def run_builder_protocol(self):
        if self.builder.is_unnamed():
            self.run_b.showMenu()
            return
        p = self.builder.current()
        p.trial_type = self.ws.trial_type
        self._run(p)

    def _run_saved(self, p):
        p.trial_type = p.trial_type or self.ws.trial_type
        ch = self.ws.profile.channel(p.output_channel)
        if ch is None or ch.direction != "output" or not ch.enabled:
            self._error("Run protocol", f"'{p.name}' drives output channel '{p.output_channel}', which is not "
                                        f"configured in this hardware profile. Open it in the Protocol Builder and "
                                        f"choose an output channel explicitly.")
            return
        self._run(p)

    def _run(self, p):
        try:
            self.ws.run_protocol(p)
        except WorkstationError as exc:
            self._error("Run protocol", str(exc))

    def _fill_run_menu(self):
        self.run_menu.clear()
        lib = self.ws.library
        names, favs = lib.names(), lib.favorites()
        if not names:
            self.run_menu.addAction("No saved protocols").setEnabled(False)
        for n in names:
            self.run_menu.addAction(("★ " if n in favs else "") + n, lambda nn=n: self._run_saved(lib.load(nn)))

    def _open_in_builder(self, p):
        self.builder.load(p)
        self.tabs.setCurrentWidget(self.protocol_page)

    def _rate_changed(self, _i):
        rate = self.rate_combo.currentData()
        if self.ws.monitoring or rate == self.ws.profile.sample_rate:
            return
        problem = ""
        p = self.ws.profile.copy()
        p.sample_rate = float(rate)
        dev = next((d for d in self.ws.discover() if d.name == p.device), None)
        errs = p.validate(dev)
        if errs:
            self._error("Sampling rate", "\n".join(errs))
        else:
            self.ws.set_profile(p)
            problem = self._save_profile()
            self._apply_profile_to_ui()
        self._sync_rate_combo()
        self._report_save_problem(problem)

    def _sync_rate_combo(self):
        r = int(self.ws.profile.sample_rate)
        i = self.rate_combo.findData(r)
        if i < 0:
            self.rate_combo.addItem(f"{r:,} S/s", r)
            i = self.rate_combo.count() - 1
        self.rate_combo.setCurrentIndex(i)

    def _window_changed(self, _i):
        self.plots.set_window(self.win_combo.currentData())
        self.settings.setValue("ui/window", self.win_combo.currentData())

    def configure_hardware(self):
        if self.export_dialog:
            self.statusBar().showMessage("Close the export window before changing hardware.", 3000)
            return
        dlg = HardwareDialog(self.ws, self)
        if dlg.exec() and hasattr(dlg, "result_profile"):
            old_sim = self.ws.profile.simulated
            if old_sim != dlg.result_profile.simulated and self.microscope.feed.state != "idle":
                self._error("Hardware configuration", "Disconnect the camera before changing simulation mode.")
                return
            try:
                self.ws.set_profile(dlg.result_profile)
            except WorkstationError as exc:
                self._error("Hardware configuration", str(exc))
                return
            problem = self._save_profile()
            if old_sim != self.ws.profile.simulated:
                self.microscope.detach_live()
                self.settings.setValue(f"data/root_{'sim' if old_sim else 'real'}", str(self.ws.experiment.data_root))
                self.microscope.select_source(self.microscope.direct, persist=False)
                key = "sim" if self.ws.profile.simulated else "real"
                root = self.settings.value(f"data/root_{key}") or str(paths.default_data_root(self.ws.profile.simulated))
                self.ws.experiment.data_root = Path(root)
            self._apply_profile_to_ui()
            self._report_save_problem(problem)

    def _set_capture_period(self, period):
        self.capture_ms = period
        self.settings.setValue("sicm/capture_ms", self.capture_ms)
        trace = self.ws.recording.stage_trace
        if isinstance(trace, SicmLink):
            trace.period_ms = self.capture_ms

    def open_settings(self, *, export_target=None, example=None):
        if self._export_busy():
            self.statusBar().showMessage("Finish or cancel export first.", 3000)
            return
        dlg = SettingsDialog(self.ws, self.theme.name, self)
        if export_target is not None:
            dlg.nav.setCurrentRow(1)
            dlg.exports.focus_target(export_target, example)
        if dlg.exec():
            if self.export_dialog:
                self.export_dialog.scan(replacements=dlg.exports.replacements())
            self.panel_ms = dlg.refresh_ms.currentData()
            self.settings.setValue("ui/panel_ms", self.panel_ms)
            self.ui_timer.setInterval(self.panel_ms)
            self._experiment_changed()
            if dlg.theme_name != self.theme.name:
                self.settings.setValue("ui/theme", dlg.theme_name)
                QMessageBox.information(self, "Theme", f"The new theme is applied the next time {APP_NAME} starts.")

    def _apply_profile_to_ui(self):
        p = self.ws.profile
        self.amp_summary.setText(f"{p.amplifier.model}  ·  External command {p.amplifier.command_mv_per_v:g} mV/V")
        self.daq_summary.setText(f"{p.device}  ·  {len(p.inputs())} inputs  ·  {len(p.outputs())} outputs  ·  {p.ao_lead_ms:g} ms output lead")
        self.plots.rebuild(p)
        self.measure.configure(p)
        for key, combo in (*self.amp_controls.items(), *self.quick_amp.items()):
            combo.setCurrentIndex(combo.findData(getattr(p.amplifier, key)))
        self.metadata_tab.configure_amplifier(p.amplifier)
        self.psd_tab.configure(p)
        self.quick.configure(p)
        self.builder.configure(p)
        self.recording_tab.refresh_files()
        self.sim_menu.menuAction().setVisible(p.simulated)
        cmd = p.channel(p.amplifier.command_channel) or (p.outputs()[0] if p.outputs() else None)
        self.ao_caption.setText("Command voltage" if cmd and cmd.id == p.amplifier.command_channel else (cmd.name if cmd else "AO"))
        self.ao_value.set_range(cmd.out_min if cmd else 0, cmd.out_max if cmd else 0, cmd.unit if cmd else "")
        widest = f"{-max(abs(cmd.out_min), abs(cmd.out_max)):.1f} {cmd.unit}" if cmd else "0.0 "
        self.arm_b.setMinimumWidth(self.arm_b.fontMetrics().horizontalAdvance(f"Arm · {widest}") + 30)
        self._sync_rate_combo()
        self.session.refresh()

    def edit_metadata(self):
        dialog = MetadataDialog(self.ws, self)
        for key, edit in self.metadata_tab.fields.items():
            if edit.isModified():
                dialog.fields[key].setText(edit.text())
        if dialog.exec():
            self._experiment_changed()

    def _folder_readers(self):
        csv = self.viewer.csv                   # one that was not cancelled reads another folder
        jobs = (self.viewer.future, csv.future if csv and csv.cancelled else None, self.file_catalog.future,
                self.file_resistance.future, self.report_future, self.psd_tab.future,
                self.export_dialog.future if self.export_dialog else None)
        return [job for job in jobs if job is not None and not job.done()]

    def _release_folder(self, folder):
        viewer = self.viewer
        if viewer.path and viewer.path.is_relative_to(folder):
            # A note that could not be saved is settled by the operator first; this is called again until then.
            if viewer.note_failed or not viewer.save_note():
                return False
            self._reopen_view = viewer.path.relative_to(folder)
            viewer.release()
        if viewer.csv and any(path.is_relative_to(folder) for path in (viewer.csv.source, viewer.csv.target)):
            viewer.cancel_export()
        self.file_resistance.cancel()
        # Never block the GUI waiting for a reader. Workstation.poll tries again.
        if self._folder_readers():
            return False
        if self.psd_tab.export_timer.isActive():
            self.psd_tab.finish_export()
        return True

    def _folder_changed(self, old, actual, error):
        if self._reopen_view is not None:
            relative, self._reopen_view = self._reopen_view, None
            if self.viewer.path is None:        # else the operator chose another file while the folder waited
                self.viewer.open(actual / relative)
        if actual.name != old.name:
            latest = self.psd_tab.latest
            if latest and latest.is_relative_to(old):
                self.psd_tab.latest = actual / latest.relative_to(old)
            # Keep in-flight photo and video contexts on the same pipette.
            self.microscope.contexts[:] = [(actual, *ctx[1:]) if ctx[0] == old else ctx
                                           for ctx in self.microscope.contexts]
            target = self.session.note_target
            if target and target.path.parent == old:
                self.session.note_target = replace(target, path=actual / target.path.name)
            self.file_catalog.cache.clear()
            self.recording_tab.files.setRowCount(0)
            self.data_files.clear()
            self.quick.file_names.clear()
            self.microscope.remember_context()
            self.session.refresh()
            self.recording_tab.refresh_files()
            self._save_experiment()
        else:
            self._refresh_data_files()          # resistances still missing were dropped for the rename
        if error:
            QMessageBox.warning(self, "Folder rename", error)

    def _experiment_changed(self):
        self.data_experiment.clear()
        self.microscope.remember_context()
        self.session.refresh()
        self.quick.file_names.clear()
        self.metadata_tab.load()
        self.recording_tab.refresh_files()
        self._save_experiment()

    def _open_data_folder(self):
        root = self.ws.experiment.data_root
        root.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(root)))

    def _inject_error(self):
        b = self.ws.backend
        if self.ws.monitoring and hasattr(b, "inject_error"):
            b.inject_error()

    def _reset_layout(self):
        self.hsplit.setSizes([980, 250, 343])
        self.vsplit.setStretchFactor(0, 1)
        self.vsplit.setStretchFactor(1, 0)
        self.vsplit.setSizes([318, 354])
        self.rsplit.setSizes([198, 116])
        for w in (self.measure, self.microscope, self.events):
            w.show()

    def _about(self):
        from ..version import build_info
        b = build_info()
        mod = {None: "unknown (needs a git checkout and git)", True: "yes, files changed since this commit",
               False: "no"}[b["dirty"]]
        QMessageBox.about(self, APP_NAME,
                          f"<b>{APP_NAME}</b> {__version__}<br>Electrophysiology acquisition workstation.<br><br>"
                          f"Commit: {b['commit']} ({b['source']})<br>Modified: {mod}<br>"
                          f"These values are stored in every recorded file (app_version, app_commit).<br><br>"
                          f"Settings: {paths.config_dir()}<br>Logs: {paths.logs_dir()}<br>"
                          f"Data: {self.ws.experiment.data_root}")

    def _show_daq_fault(self, payload) -> None:
        safe = "The static safe output write was accepted by the driver." if payload.get("safe_output") else \
            "Could not confirm that outputs returned to safe values. Check the hardware."
        recorded = self.ws.fault_session
        affected = f"Affected file: {recorded.path.name}\n" if recorded else ""
        box = QMessageBox(QMessageBox.Critical, "",
                          f"Acquisition stopped: {payload.get('message', '')}\n\n{affected}{safe}",
                          QMessageBox.Ok, self)
        box.setWindowTitle("DAQ fault")     # macOS message boxes have no title
        box.setTextFormat(Qt.PlainText)
        open_log = box.addButton("Open log", QMessageBox.ActionRole)
        open_log.clicked.disconnect()       # a message box closes on any of its buttons; this one only opens the folder
        open_log.clicked.connect(self._open_log_folder)
        box.setDefaultButton(QMessageBox.Ok)
        box.setEscapeButton(QMessageBox.Ok)
        box.exec()
        box.deleteLater()

    @staticmethod
    def _open_log_folder():
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.logs_dir())))

    # ==================================================================
    # Events and periodic update
    # ==================================================================
    def _on_event(self, topic, payload):
        if topic == "event.added":
            self.events.append(payload)
            if payload.get("type") == ACQUISITION_NOTE or is_legacy_file_note(payload):
                self.session.sync_note()
                self.recording_tab.update_file_note(payload)
                self.data_files.update_file_note(payload)
                self.viewer.update_file_note(payload)
                if self.file_catalog.future is not None:
                    self._refresh_data_files()      # the list being read may not have this note yet
            if payload.get("source") == "user" or payload.get("type") in MARKED_EVENTS:
                self.plots.add_marker(payload.get("sample_index"), payload.get("type", ""))
        elif topic == "acquisition.error":
            self._show_daq_fault(payload)
        elif topic in ("recording.data_lost", "recording.error"):
            msg = payload.get("message", "")
            if msg != self._error_shown:
                self._error_shown = msg
                QMessageBox.critical(self, "Recording problem", msg)
        elif topic == "safety.unconfirmed":
            QMessageBox.critical(self, "Safe output not confirmed", str(payload))
        elif topic == "journal.unsaved":
            count = payload["count"]
            self.journal_label.setVisible(bool(count))
            if count:
                self.journal_label.setText(f"● Event log not saved ({count})")
                self.journal_label.setToolTip(
                    f"{count} event or protocol log entries could not be written:\n{payload['message']}\n\n"
                    "They are kept in memory and written when the data folder is available again. "
                    "Do not close LDA before then; a copy is in the program log folder "
                    "(unsaved-journal-entries.jsonl).")
                self.statusBar().showMessage("The event log could not be written. Check the data disk.", 15000)
            elif payload["recovered"]:
                self.statusBar().showMessage(f"Event log saved: {payload['recovered']} waiting entries written.", 15000)
        elif topic == "folder.changed":
            self._folder_changed(*payload)
        elif topic == "ui.error":
            self._error("Automation stopped", str(payload))
        elif topic == "acquisition.ao_margin_low":
            self.statusBar().showMessage(f"Output buffer margin fell to {payload:.0f} ms. If this repeats, increase "
                                         f"the output lead time in Hardware configuration.", 8000)
        elif topic == "sweep.changed":
            self.quick.step.update_trial()
        elif topic in ("recording.created", "recording.started", "recording.stopping", "recording.file_changed", "ui.recording_finished"):
            self.session.sync_note()
            if topic in ("recording.created", "recording.stopping"):
                return
            if topic == "ui.recording_finished":
                self.psd_tab.recording_finished(payload)
            self.quick.file_names.clear()
            self.session.update_next()
            self.recording_tab.refresh_files()

    def _fit_record_width(self):
        """Lengthen the Next file button into top-bar space that would otherwise stay empty.

        At 1536 px (the lab screen) everything just fits, so the button keeps its base width there.
        In a wider window the Note field grows first; what is left after that goes to this button,
        so more of the file name is readable. No other control changes its width.
        """
        bar = self.control_scroll.widget()
        low, high = RECORD_WIDTH
        current = self.record_b.minimumWidth()
        needed = bar.minimumSizeHint().width() - (current - low)        # top bar with the button at `low`
        note_room = self.session.maximumWidth() - self.session.minimumSizeHint().width()
        spare = self.control_scroll.viewport().width() - needed - note_room
        width = max(low, min(high, low + spare))
        if width != current:
            self.record_b.setFixedWidth(width)

    def eventFilter(self, watched, event):
        scroll = getattr(self, "control_scroll", None)
        if scroll is not None and watched is scroll.viewport() and event.type() == QEvent.Resize:
            self._fit_record_width()
        return super().eventFilter(watched, event)

    def _update_export_controls(self):
        reason = blocked(self)
        if self._export_busy() and self.export_dialog.stage == "Generating reports":
            reason = "Wait for report generation to finish."
        self.export_button.setEnabled(not reason)
        self.export_button.setToolTip(reason or "Back up experiments and media to drives")
        self.report_button.setEnabled(self.report_future is None and not self._export_busy())
        self.monitor_b.setEnabled(self.ws.monitoring or not self._export_busy())

    def _update_ui(self):
        self._finish_report()
        self._update_export_controls()
        self._update_video_label()
        recorder = self.ws.recording
        trace = recorder.stage_trace
        can_change = not recorder.active and recorder.idle
        network = isinstance(trace, SicmLink)
        self.sicm_action.setEnabled(can_change and not network)
        self.sicm_ip.setEnabled(can_change)
        self.find_stage_button.setEnabled(self.sicm_action.isEnabled())
        self.stage_ip_button.setEnabled(can_change)
        self.stage_connect.setEnabled(can_change)
        self.stage_disconnect.setEnabled(can_change and trace is not None)
        # QStatusBar hides ordinary widgets for the duration of a temporary message.
        if trace is None:
            self.stage_label.setText("SICM ○ not connected")
        values = {}
        self.measure.sicm_timing.setVisible(trace is not None)
        if trace:
            status, detail = trace.status()
            peer = trace.peer_name if network else "CSV"
            row = trace.latest()
            if row and abs(time.time() - row[0]) <= 3 and (status == "Invalid" or status.endswith("µm")):
                if row[2] == "decoded":
                    values["Motor Z"] = row[1]
                if len(row) > 4:
                    values.update(row[4])
            self.stage_label.setText(f"SICM: {peer or 'Connected'}" if status.endswith("µm") else f"SICM: {status}")
            if network:
                if trace.actual_hz is not None and status.endswith("µm"):
                    self.stage_label.setText(f"SICM: {peer} · {trace.actual_hz:.1f} Hz")
                fresh = status == "Invalid" or status.endswith("µm")
                measured = f"{trace.actual_hz:.1f}" if fresh and trace.actual_hz is not None else "—"
                clock = "Waiting for clock"
                if fresh and row and len(row) >= 8:
                    offset = row[7].offset
                    clock = f"Clock aligned · SICM {offset*1000:+.1f} ms" if math.isfinite(offset) else "Legacy reader · clock uncorrected"
                elif not fresh and row:
                    clock = "Waiting for fresh data"
                self.measure.sicm_timing.setText(
                    f"{clock}\nCapture {measured} Hz · target {1000/self.capture_ms:g} Hz · panel {1000/self.panel_ms:g} Hz")
                detail = f"{trace.clock_detail} · capture target {1000/self.capture_ms:g} Hz"
            else:
                self.measure.sicm_timing.setText(f"CSV · clock uncorrected · panel {1000/self.panel_ms:g} Hz")
            self.stage_label.setToolTip(f"{trace.path} — {detail}")
        for name in ("Motor Z", "Piezo Z"):
            value = values.get(name)
            self.measure.rows[name].setText(f"{value:g} µm" if value is not None else "—")
        ws, t = self.ws, self.theme
        st = ws.status()
        mon, rec, armed, run = st["monitoring"], st["recording"], st["armed"], st["protocol"]
        active = bool(run and run.state.active)
        self.monitor_b.setChecked(mon)
        self.monitor_b.setText("Monitoring" if mon else "Monitor")
        self.record_b.setChecked(rec is not None)
        self.record_b.setEnabled(mon)
        self.arm_b.setChecked(armed)
        self.arm_b.setEnabled(mon and bool(ws.profile.outputs()))
        self.zero_b.setEnabled(armed)
        self.run_b.setEnabled(armed and not active)
        self.stopp_b.setEnabled(active or ws.sweep_auto_running)
        self.rate_combo.setEnabled(not mon)
        self.hardware_button.setEnabled(not mon)
        self.protocol_actions.setCurrentWidget(self.stopp_b if active or ws.sweep_auto_running else self.run_b)
        p = ws.profile
        cmd = p.channel(p.amplifier.command_channel) or (p.outputs()[0] if p.outputs() else None)
        v = ws.output_value(cmd.id) if (cmd and mon) else None
        missing = bool(mon and cmd and ws.sample_index > 0 and v is None)
        if missing and not self._ao_missing:
            history = ws.output.history
            logging.getLogger(__name__).warning(
                "Command voltage unavailable: channel=%s AI next=%d AO history=[%s,%s) armed=%s worker=%s",
                cmd.id, ws.sample_index, history.start if history is not None else None,
                history.end if history is not None else None, armed, ws.acquisition.running)
        self._ao_missing = missing
        if v is None:
            reason = (ws.last_error or "Monitoring is off.") if not mon else (
                "No enabled command output." if not cmd or cmd not in p.outputs() else
                f"No AO stream sample for AI index {max(0, ws.sample_index - 1)}.")
            self.ao_value.setToolTip(reason)
        else:
            self.ao_value.setToolTip("Command from the output stream, expressed in the configured channel units")
        self.ao_value.setText(f"{v:.1f} {cmd.unit}" if v is not None else f"— {cmd.unit if cmd else ''}")

        self.workspace_title.setText(f"{APP_NAME} · {ws.experiment.experiment_id}")
        port = cmd.physical.upper() if cmd else "AO"
        self.ao_caption.setText(f"Output · {port}" + (" armed" if armed else ""))
        self.arm_b.setText(self.ao_value.text() if armed else ("Arm · " + self.ao_value.text() if mon else "Arm"))
        self.arm_b.setToolTip(self.ao_value.toolTip() + (" · Click to disarm" if armed else " · Click to arm"))
        self.output_tile.setToolTip(self.arm_b.toolTip())
        self.zero_tile.setToolTip(self.zero_b.toolTip())
        self.input_tile.setToolTip(st["error"] if st["error"] and not mon else self.monitor_b.toolTip())
        for tile, state in ((self.input_tile, "ok" if mon else "idle"),
                            (self.output_tile, "armed" if armed else "idle"),
                            (self.zero_tile, "armed" if armed else "idle"),
                            (self.protocol_tile, "run" if active or ws.sweep_auto_running else "idle"),
                            (self.record_tile, "rec" if rec else "idle")):
            if tile.property("state") != state:
                tile.setProperty("state", state)
                tile.style().unpolish(tile)
                tile.style().polish(tile)
        if st["error"] and not mon:
            self.pill_mon.setText(_dot(t["rec"], "DAQ fault"))
            self.pill_mon.setToolTip(st["error"])
        else:
            self.pill_mon.setText("Inputs")
        if active:
            el = run.elapsed(st["sample_index"]) if run.state != ProtocolState.PREPARING else 0.0
            self.protocol_status = _dot(t["accent"], f"Protocol: {el:.1f} / {run.duration:.1f} s")
            self.pill_proto.setToolTip(f"{run.state.value}: {run.protocol.name}")
        elif ws.sweep_auto_running:
            self.protocol_status = _dot(t["accent"], "Protocol: waiting for next trial")
        else:
            self.protocol_status = _dot(t["faint"], "Protocol: Idle")
        idle = not active and not ws.sweep_auto_running
        if idle:
            self._show_builder_protocol()
        else:
            self._shown_protocol = None
            self.pill_proto.setText(self.protocol_status)
        action_tip = self.protocol_actions.currentWidget().toolTip()
        # The caption lets the pointer through, so its full name has to be in the segment's own tooltip.
        self.protocol_tile.setToolTip(self.pill_proto.toolTip() if active else
                                      f"{self.pill_proto.toolTip()}\n{action_tip}" if idle else action_tip)

        dev = f"{'Simulation' if p.simulated else 'NI-DAQmx'}: " + (
            f"{ws.device_info.product.split(' (')[0]} ({p.device})" if ws.device_info and not p.simulated else p.device)
        col = t["rec"] if st["error"] else t["ok"] if mon else t["faint"]
        self.st["hw"].setText("DAQ " + _dot(col, dev))
        amp = p.amplifier
        self.st["amp"].setText(f"Amp · {amp.model} · α {amp.alpha:g} · {amp.filter_khz:g} kHz")
        file = self.viewer.file if self.stack.currentWidget() is self.data_page else None
        self.file_version.setVisible(bool(file))
        if file:
            self.file_version.setText(f"Recorded with {file.props.get('app_version', 'unknown')} · {file.props.get('app_commit', 'unknown')}")
        if self.devices.isVisible():
            self.camera_source.setText(str(self.microscope.watcher.folder or ""))
            self.camera_archive.setText(str(ws.experiment.media_index().parent))
        self.st["camera"].setText(f"{'Camera' if self.microscope.direct else 'NIS'} · {self.microscope.status.text()}")
        self.st["rate"].setText(f"{p.sample_rate/1000:g} kS/s")
        backlog = ws.acquisition.stats.get("input_backlog", 0) if mon else 0
        self.st["buf"].setText(f"Buffer: {backlog / p.sample_rate:.2f} s ({backlog:,} samples)")
        self.st["drop"].setText(f"Dropped: {ws.recording.dropped_samples:,}")
        if st["disk_free"] is not None and ws.disk_total:
            self.st["disk"].setText(f"Disk: {fmt_bytes(st['disk_free'])} free "
                                    f"({100 * st['disk_free'] / ws.disk_total:.0f}%)")
        saturated = sorted(st["saturated"]) if mon else []
        self.saturation_label.setVisible(bool(saturated))
        if saturated:
            self.saturation_label.setText(f"● Input saturated: {', '.join(saturated)}")
        self.measure.update_values()
        if self.large_view and self.large_view.subscribed:
            self.large_view.sync()
        naming = (ws.trial_type, ws.experiment.trial_label, self.session.trial_no.value())
        if naming != getattr(self, "_quick_naming", None):
            self.quick.file_names.clear()
            self._quick_naming = naming
        self.quick.update_state()
        self.builder.update_state(armed and mon, active)
        self.recording_tab.update_state()
        name = file_label(rec.name if rec else self.recording_tab._next_name)
        self._fit_record_width()
        self.record_b.setText(self.record_b.fontMetrics().elidedText(name, Qt.ElideMiddle, self.record_b.minimumWidth() - 48))
        self.record_b.setToolTip(name)
        self.record_tile.setToolTip(name)
        self.pill_rec.setText(_dot(t["rec"], f"Recording {fmt_duration(rec.duration())}") if rec else "Next file")
        self._update_page_status(mon, bool(st["error"]), armed and cmd is not None, port, name)

    def _show_builder_protocol(self):
        """While idle, the caption above Run Protocol names what the button would run."""
        label, name, unnamed = self.pill_proto, self.builder.protocol.name, self.builder.is_unnamed()
        key = (name, unnamed, label.width(), label.font().key())
        if key == self._shown_protocol:
            return
        self._shown_protocol = key
        dot_font = QFont(label.font())
        dot_font.setPixelSize(DOT_PIXELS)
        metrics = label.fontMetrics()
        room = label.width() - QFontMetrics(dot_font).horizontalAdvance("●") - metrics.horizontalAdvance("\u00a0") - 2
        shown = html.escape(metrics.elidedText(name, Qt.ElideRight, room))
        color = self.theme["armed" if unnamed else "faint"]
        label.setText(_dot(color, f"<span style='color:{color}'>{shown}</span>" if unnamed else shown))
        label.setToolTip(name)
        self.run_b.setToolTip(UNNAMED_RUN_TIP if unnamed else RUN_TIP)

    def _update_page_status(self, monitoring, fault, armed, port, file_name):
        t, gap = self.theme, "&nbsp;&nbsp;·&nbsp;&nbsp;"
        value = self.ao_value.text()
        inputs = "Monitoring" if monitoring else _dot(t["rec"], "DAQ fault") if fault else "Inputs off"
        output = (f"<span style='color:{t['armed']}; font-weight:600'>{html.escape(f'{port} ARMED {value}')}</span>" if armed
                  else f"{html.escape(self.ao_caption.text())}{gap}{html.escape(value)}")
        text = gap.join((inputs, output, f"{self.pill_rec.text()} {html.escape(file_name)}"))
        if self.page_status.text() != text:
            self.page_status.setText(text)
            self.page_status.setToolTip(QTextDocumentFragment.fromHtml(text).toPlainText().replace("\u00a0", " "))

    # ==================================================================
    # Persistence
    # ==================================================================
    def _save_experiment(self):
        self.settings.setValue("experiment/state", json.dumps(self.ws.experiment.state(), default=str))
        self.settings.setValue("experiment/trial_type", self.ws.trial_type)
        self.settings.setValue("experiment/recent", json.dumps(self.session.recent_ids[:12]))

    def dispose_microscope(self):
        view, self.large_view = self.large_view, None
        if view is not None:
            view.close_view("main window closing")
            release_plot_menus(view)
            view.deleteLater()
            # Outside exec() (including an exception escaping it), no event
            # loop remains to deliver deferred deletion of this top-level.
            if not self.thread().loopLevel():
                QApplication.sendPostedEvents(view, QEvent.DeferredDelete)
                gc.collect()

    def closeEvent(self, e):
        if not self.session.save_note() or not self.viewer.flush_note(self.close):
            e.ignore()
            return
        ws = self.ws
        details = self._active_acquisition_details()
        preparing = self._export_busy() and self.export_dialog.stage == "Generating reports"
        if preparing:
            # The modal question runs a nested event loop. Do not start copying
            # while the operator is deciding whether to stop.
            self.export_dialog.timer.stop()
            details = "\n".join(filter(None, [details, "Preparing reports. The current report can finish. "
                                                      "No more reports or copies will start if you quit."]))
        elif self._export_busy() and self.export_dialog.stage == "Copying":
            details = "\n".join(filter(None, [details, "Export in progress. The current Windows copy can finish "
                                                      "after LDA closes. No further batches will start."]))
        if self.viewer.csv and not self.viewer.csv.future.done():
            details = "\n".join(filter(None, [details, f"CSV export: {self.viewer.csv.target.name} "
                                                        "(it will be cancelled, no file is written)"]))
        if self.microscope.movie is not None:
            details = "\n".join(filter(None, [details, f"Microscope video: {self.microscope.movie.path.name} "
                                                        "(it will be saved before LDA closes)"]))
        if details:
            if QMessageBox.question(self, "Quit", f"{details}\n\nStop and quit?") \
                    != QMessageBox.Yes:
                if preparing:
                    self.export_dialog.timer.start()
                e.ignore()
                return
        self.microscope.set_shutting_down(True)
        if self.export_dialog:
            self.export_dialog.shutdown()
        self.viewer.cancel_export()
        ws.shutdown()
        if ws.acquisition.worker_alive:
            self.microscope.set_shutting_down(False)
            self._error("DAQ still stopping", "Waiting for DAQ cleanup. Check the output independently before closing.")
            e.ignore()
            return
        for tm in (self.plot_timer, self.ui_timer, self.poll_timer, self.diagnostic_timer):
            tm.stop()
        ws.poll()
        # Wait until every queued sample is on disk (no fixed timeout); only a dead writer ends the wait.
        t0, shown = time.time(), False
        while not ws.recording.idle and ws.recording.writer_alive:
            if not shown and time.time() - t0 > 0.5:
                self.statusBar().showMessage("Writing the remaining recorded data to disk…")
                shown = True
            QApplication.processEvents()
            time.sleep(0.05)
        if ws.experiment.corrections_pending and ws.recording.idle:
            self.viewer.release()
            self.file_resistance.cancel()
            wait(self._folder_readers())
            ws.experiment.flush_corrections()
        s = self.settings
        s.setValue("ui/geometry", self.saveGeometry())
        for sp, key in ((self.vsplit, "ui/v3/vsplit"), (self.hsplit, "ui/v3/hsplit"), (self.rsplit, "ui/v3/rsplit_two_panels")):
            s.setValue(key, sp.saveState())
        s.setValue(f"data/root_{'sim' if ws.profile.simulated else 'real'}", str(ws.experiment.data_root))
        self._save_experiment()
        s.setValue("recording/options", json.dumps(ws.record_options.__dict__))
        if ws.recording.stage_trace:
            ws.recording.stage_trace.close()
        self.statusBar().showMessage("Saving the microscope video…")
        # shutdown() processes events while releasing the camera and saving
        # video. Keep the owner alive but prevent F8 from reopening it.
        if self.large_view is not None:
            self.large_view.close_view("main window closing")
        self.microscope.shutdown()
        self.dispose_microscope()
        release_plot_menus(self)
        self.file_catalog.shutdown()
        self.file_resistance.shutdown()
        self.report_worker.shutdown(wait=False, cancel_futures=True)
        self.viewer.close()
        super().closeEvent(e)
