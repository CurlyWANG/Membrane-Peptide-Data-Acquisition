"""Workstation: the single entry point the UI talks to.

Coordinates hardware, acquisition, output, recording, protocols and the experiment
manager. Methods are called from the UI thread; engine callbacks arriving from
worker threads only touch thread-safe state or queue work for poll().
"""
from __future__ import annotations

import collections
import json
import logging
import sqlite3
import math
import shutil
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .. import APP_NAME, __version__
from ..hardware import backend_class
from ..hardware.xe_stage import StageBuffer
from ..hardware.config import HardwareProfile, default_profile
from ..protocols.library import ProtocolLibrary
from ..protocols.models import Protocol
from ..protocols.parameter_sweep import ParameterSweep
from ..storage.file_manager import ExperimentManager
from ..storage.file_notes import NoteTarget, latest_saved_recording
from ..storage.media_index import register, register_session, relative
from .acquisition import AcquisitionEngine
from .event_bus import EventBus
from .models import ProtocolState
from .output import OutputEngine, OutputError
from .protocol_engine import ProtocolEngine, ProtocolError
from .recording import RecordingEngine, RecordingSeries

log = logging.getLogger(__name__)
STOP_PENDING = "DAQ cleanup is still pending. Output is unconfirmed. Restart is blocked until cleanup finishes."


class WorkstationError(RuntimeError):
    pass


@dataclass
class RecordOptions:
    mode: str = "continuous"        # continuous | timed | repeated | segmented
    duration_s: float = 10.0
    repeat_count: int = 3
    interval_s: float = 5.0         # gap between the end of one file and the start of the next
    pre_record_s: float = 0.0
    post_record_s: float = 0.0


class Workstation:
    def __init__(self, profile: Optional[HardwareProfile] = None, data_root: Optional[Path] = None,
                 library_dir: Optional[Path] = None):
        self.cell = "Cell1"
        self.bus = EventBus()
        self.output = OutputEngine(self.bus)
        self.acquisition = AcquisitionEngine(self.bus)
        self.recording = RecordingEngine(self.bus)
        self.protocols = ProtocolEngine(self.bus, self.output, self.recording)
        self.acquisition.add_sink(self.recording.consume)
        self.acquisition.add_sink(self.protocols.on_block)

        self.profile = profile or default_profile()
        self._manual = None
        self.restore_pending = False
        self.loopback_candidate = None
        self.settings_sync = ""
        root = Path(data_root) if data_root else Path.home() / "LDA-Data" / "Simulated"
        self.experiment = ExperimentManager(
            root, simulated=self.profile.simulated, amplifier_snapshot=lambda: asdict(self.profile.amplifier))
        self.library = ProtocolLibrary(library_dir or Path.home() / ".lda-protocols")
        self.sweep = ParameterSweep()
        self.record_options = RecordOptions()
        self.trial_type = "IV"

        self.backend = None
        self.sim_model = None                 # SimModel shared by simulated backends (set by the UI)
        self.device_info = None
        self.monitoring = False
        self.last_error = ""
        self.disk_free: Optional[int] = None
        self.disk_total: Optional[int] = None
        self._disk_checked = 0.0
        self._journal_unsaved = 0
        self._deferred: collections.deque = collections.deque()
        self._last_note_targets = {}
        self._sweep_auto: Optional[dict] = None
        self._repeat: Optional[dict] = None
        self._run_history: collections.deque = collections.deque(maxlen=200)
        self._sweep_runs: dict = {}
        self.device_simulated = False

        self.bus.subscribe("acquisition.fault", self._on_acquisition_error)
        self.bus.subscribe("acquisition.stopped", self._on_acquisition_stopped)
        self.bus.subscribe("recording.error", self._on_recording_error)
        self.bus.subscribe("recording.data_lost", self._on_recording_error)
        self.bus.subscribe("output.changed", self._on_output_changed)
        self.bus.subscribe("recording.finished", self._on_recording_finished)
        self.bus.subscribe("protocol.state", self._on_protocol_state)

    # ==================================================================
    # Configuration
    # ==================================================================
    @property
    def simulated(self) -> bool:
        return self.profile.simulated

    @property
    def manual_profile(self):
        return self._manual or self.profile

    def _restore_manual(self):
        if self._manual is not None:
            self.profile, self._manual = self._manual, None
            self.acquisition.settings_monitor = None
            self.settings_sync = ""
        self.restore_pending = False

    def set_profile(self, profile: HardwareProfile) -> None:
        if self.monitoring or self.acquisition.worker_alive or self.restore_pending:
            raise WorkstationError("Stop monitoring before changing the hardware configuration.")
        errs = profile.validate()
        if errs:
            raise WorkstationError("\n".join(errs))
        self.profile = profile
        self.experiment.simulated = profile.simulated
        self.bus.publish("profile.changed", profile)

    def set_amplifier(self, **changes) -> list[str]:
        """Update amplifier settings (alpha, beta, filter_khz) while running.

        Linked channel scales are re-derived. The change is logged as an event and as a
        marker (with the new scales) in the active recording; raw DAQ volts in the file are
        unaffected, so earlier and later samples can each be rescaled correctly.
        """
        if self.restore_pending:
            raise WorkstationError("Wait for monitoring cleanup before editing the amplifier.")
        profile, manual = self.profile, self._manual
        amp = profile.amplifier
        if manual is not None:
            locked = {"current_channel", "vmon_channel", "command_channel", "auto_scale"}
            if changes.keys() & locked:
                raise WorkstationError("Stop monitoring to change amplifier wiring.")
            for k, v in changes.items():
                setattr(manual.amplifier, k, v)
            manual.amplifier.apply_to(manual.channels)
        old = {k: getattr(amp, k) for k in changes}
        for k, v in changes.items():
            setattr(amp, k, v)
        changed = amp.apply_to(profile.channels)
        if manual is not None and profile.simulated:
            # The simulator generates signal volts using the manual channel scales.
            amp.apply_to(self.backend.profile.channels)
        diff = ", ".join(f"{k} {old[k]:g} → {changes[k]:g}" for k in changes if old[k] != changes[k])
        if diff:
            scales = {c.id: c.scale for c in profile.channels}
            sample = self.acquisition.next_index if self.monitoring else None
            self.recording.add_calibration(sample, {c.id: (c.scale, c.offset) for c in profile.channels},
                                           asdict(amp))
            self.recording.add_marker(sample, "amplifier_change", diff, {"scales": scales})
            self.add_event("Amplifier changed", diff, sample, internal=True)
        return changed

    def discover(self):
        return backend_class(self.profile.backend).discover()

    # ==================================================================
    # Monitoring
    # ==================================================================
    def start_monitoring(self) -> None:
        if self.monitoring:
            return
        if self.acquisition.worker_alive or self.restore_pending:
            raise WorkstationError("Previous DAQ session is still stopping. Wait for hardware cleanup.")
        if self.acquisition.release_error:
            # Retry releasing the old task before touching the new session's configuration.
            try:
                self.backend.stop()
            except Exception as exc:
                raise WorkstationError(f"Previous DAQ tasks could not be released: {exc}") from exc
            if self.output.outputs and not self.backend.emergency_safe(self.output.safe_raw()):
                raise WorkstationError("Previous DAQ session released, but its static safe output write failed.")
            self.acquisition.release_error = ""
        p = self.profile
        devices = self.discover()
        dev = next((d for d in devices if d.name == p.device), None)
        if dev is None:
            if p.simulated:
                dev = devices[0] if devices else None
            else:
                found = ", ".join(d.name for d in devices) or "none"
                raise WorkstationError(
                    f"Device '{p.device}' was not found (NI devices found: {found}). Check the driver and "
                    f"cabling, or switch to the Simulation profile. {APP_NAME} never substitutes simulated "
                    f"data for a missing device.")
        errs = p.validate(dev)
        if errs:
            raise WorkstationError("Hardware configuration is invalid:\n" + "\n".join(errs))
        self.device_info = dev
        self.device_simulated = bool(p.simulated or (dev is not None and dev.simulated))
        self.experiment.simulated = self.device_simulated
        cls = backend_class(p.backend)
        expanded = p.acquisition_profile()
        self.backend = cls(expanded, model=self.sim_model) if p.simulated else cls(expanded)
        if expanded is p:
            # Preserve the base configuration path, including its original exceptions.
            self._configure_monitoring(p)
        else:
            try:
                from .telegraph import SettingsMonitor
                self.loopback_candidate = None
                self._manual = p
                self.profile = p = p.copy()
                self.acquisition.settings_monitor = SettingsMonitor(p, expanded)
                self.backend.device_info = dev
                self.settings_sync = "simulated" if self.device_simulated else "unverified"
                self._configure_monitoring(p)
            except Exception as exc:
                self._restore_manual()
                raise WorkstationError(str(exc)) from exc
        self.last_error = ""
        self.monitoring = True
        try:
            if self._manual is not None and not self.device_simulated:
                self.acquisition.start(self.backend, p, self.output, on_ready=self._check_loopback)
            else:
                self.acquisition.start(self.backend, p, self.output)
        except Exception as exc:
            self._restore_manual()
            self.monitoring = False
            raise WorkstationError(str(exc)) from exc
        if self.monitoring:
            self.bus.publish("monitoring", True)

    def _configure_monitoring(self, profile):
        self.output.configure(profile)
        self.recording.configure(profile, self.acquisition, self._root_props())
        self.protocols.configure(profile)

    def _check_loopback(self):
        """After NI readback, before the first acquisition block or started notification."""
        self.loopback_candidate = dict(request=self.profile.wiring(), actual=self.backend.readback)
        if self.loopback_candidate == self.profile.telegraph.verified:
            self.settings_sync = "verified (loopback test confirmed by user)"
        else:
            self.settings_sync = "unverified"
        self.recording.extra_root["sync_status"] = self.settings_sync

    def stop_monitoring(self, reason: str = "monitoring stopped") -> None:
        if not self.monitoring:
            return
        self._sweep_auto = None
        self._repeat = None
        self.protocols.stop(reason)
        self.recording.stop(reason)
        if self.output.outputs and self.acquisition.running:
            self.output.disarm(reason)
            time.sleep(min(1.0, self.profile.ao_lead_ms / 1000.0 + 0.06))  # let safe values play out
        stopped = self.acquisition.stop()
        self.recording.force_finish(reason)
        self.protocols.monitoring_stopped(reason)
        self._restore_manual()
        self.monitoring = False
        self.bus.publish("monitoring", False)
        if not stopped:
            self.last_error = STOP_PENDING
            log.error(STOP_PENDING)
            self.add_event("DAQ stop pending", STOP_PENDING, self.sample_index, internal=True)
            self.bus.publish("safety.unconfirmed", STOP_PENDING)

    @property
    def sample_index(self) -> int:
        return self.acquisition.next_index

    # ==================================================================
    # Output
    # ==================================================================
    def arm_output(self, armed: bool) -> None:
        if armed:
            if not self.monitoring:
                raise WorkstationError("Start monitoring before arming the output.")
            try:
                self.output.arm()
            except OutputError as exc:
                raise WorkstationError(str(exc)) from exc
            self.add_event("Output armed", "", internal=True)
        else:
            self._sweep_auto = None
            if self.monitoring:
                self.protocols.safety_stop("disarm")
            self.add_event("Output disarmed", "Safe output requested", internal=True)

    def set_output(self, channel_id: str, value: float) -> None:
        try:
            self.output.set_hold(channel_id, value, "manual")
        except OutputError as exc:
            raise WorkstationError(str(exc)) from exc

    def zero_outputs(self) -> list[str]:
        """Set every output not driven by a protocol to 0 (requires arming). Returns problems."""
        if not self.monitoring or not self.output.armed:
            return ["Output is not armed. No new zero command was submitted."]
        problems = []
        for c in self.output.outputs:
            try:
                self.output.set_hold(c.id, 0.0, "zero output")
            except OutputError as exc:
                problems.append(f"{c.name}: {exc}")
        return problems

    def media_event(self, kind, path, context, cell, index, start, end, extra, *, publish=True):
        folder, experiment, pipette = context
        register(index, kind, path, experiment, pipette, cell, start, end)
        info = dict(extra, cell=cell, experiment=experiment, pipette=pipette,
                    media_index=relative(index, folder), media_path=relative(path, index.parent))
        event = self.experiment.add_event({"photo": "Image captured", "video": "Video saved"}[kind],
                                          path.name, extra=info, folder=folder)
        if publish:  # Background writers publish on the UI thread after completion.
            self.bus.publish("event.added", event)
        return event

    def import_image(self, path: Path, updated: bool = False, context=None, *, cell=None, stem=None, index=None) -> dict:
        from ..hardware.cameras.folder_watch import import_image
        exp = self.experiment
        context = context or (exp.folder(), exp.experiment_id, exp.pipette)
        cell = cell or self.cell
        index = index or exp.media_index()
        dest, info = import_image(Path(path), index.parent / cell / f"Pipette-{context[2]:02d}", stem)
        stamp = info["signature"][1]
        info["updated"] = updated
        try:
            return self.media_event("photo", dest, context, cell, index, stamp, stamp, info)
        except sqlite3.Error:
            dest.unlink(missing_ok=True)
            raise

    def output_value(self, channel_id: str) -> Optional[float]:
        """Value being generated now (at the newest acquired sample)."""
        if not self.monitoring:
            return None
        return self.output.value_at(channel_id, max(0, self.acquisition.next_index - 1))

    # ==================================================================
    # Recording
    # ==================================================================
    def _hardware_json(self):
        p = self.manual_profile
        data = p.to_dict()
        if p.telegraph:
            active = {c.id for c in p.setting_inputs()}
            if active:
                data["telegraph"] = {key: value for key, value in data["telegraph"].items()
                                     if "tg_" + key in active}
            else:
                del data["telegraph"]
        return json.dumps(data, ensure_ascii=False)

    def _root_props(self) -> dict:
        p = self.profile
        if p.simulated or getattr(self, "device_simulated", False):
            sync = "simulated"
        elif p.setting_inputs():
            sync = self.settings_sync or "unverified"
        else:
            sync = "verified (loopback test confirmed by user)" if p.sync_verified else "unverified"
        sync_method = getattr(self.backend, "sync_method", "") or f"AO clocked by /{p.device}/ai/SampleClock"
        from ..version import build_info
        b = build_info()
        return {"app": APP_NAME, "app_version": __version__,
                "app_commit": b["commit"],
                "app_commit_dirty": "unknown" if b["dirty"] is None else ("yes" if b["dirty"] else "no"),
                "app_describe": b["describe"],
                "app_commit_source": b["source"],
                "simulated": bool(p.simulated or getattr(self, "device_simulated", False)),
                "device_simulated": bool(getattr(self, "device_simulated", False)),
                "backend": p.backend, "device": p.device, "hardware_profile": p.name,
                "hardware_json": self._hardware_json(),
                "sync_method": sync_method, "sync_status": sync}

    def _metadata_snapshot(self, mode: str, protocol: Optional[Protocol] = None) -> dict:
        md = self.experiment.recording_metadata()
        exp = self.experiment
        md["media"] = dict(experiment=exp.experiment_id, pipette=exp.pipette, cell=self.cell,
                           index=relative(exp.media_index(), exp.folder()))
        a, p = self.profile.amplifier, self.profile
        md["acquisition"] = {
            "sampling_rate": p.sample_rate, "amplifier": a.model, "alpha": a.alpha, "beta": a.beta,
            "filter_khz": a.filter_khz, "command_mv_per_v": a.command_mv_per_v, "hardware_profile": p.name,
            "device": p.device, "recording_mode": mode,
            "channels": [{"id": c.id, "name": c.name, "physical": c.physical, "direction": c.direction,
                          "unit": c.unit, "scale": c.scale, "offset": c.offset, "role": c.role}
                         for c in p.inputs() + p.outputs()],
        }
        if protocol is not None:
            md["acquisition"]["protocol"] = protocol.name
        return md

    def next_file_name(self, trial_type: Optional[str] = None) -> str:
        return self.experiment.next_file(trial_type or self.trial_type).name

    def start_recording(self, trial_type: Optional[str] = None) -> None:
        if not self.monitoring:
            raise WorkstationError("Start monitoring before recording.")
        active = self.recording.active
        if active is not None:
            if active.owner == "protocol":
                self.recording.transfer_to_manual()
                self.add_event("Recording", f"{active.name} continues as a manual recording", internal=True)
                return
            raise WorkstationError("A recording is already running.")
        self._check_disk()
        opts = self.record_options
        mode = opts.mode
        segmented = mode == "segmented"
        length = int(round(opts.duration_s * self.profile.sample_rate))
        if segmented and (length < 1 or opts.repeat_count < 1):
            raise WorkstationError("Choose a positive file duration and number of files.")
        trial = trial_type or self.trial_type
        try:
            path = self.experiment.claim_file(trial)
            s = self.recording.create(path, "manual", mode, self._metadata_snapshot(mode),
                                      {"trial_type": trial, "trial_label": self.experiment.trial_label})
        except Exception as exc:
            raise WorkstationError(f"Could not create the {trial} recording: {exc}") from exc
        rate = self.profile.sample_rate
        start = max(0, self.acquisition.next_index - int(opts.pre_record_s * rate))
        end = None
        if mode in ("timed", "repeated"):
            end = self.acquisition.next_index + int(round(opts.duration_s * rate))
        if segmented:
            # Freeze the naming context so a later label or pipette edit cannot redirect the series.
            naming = ExperimentManager(self.experiment.data_root, self.experiment.simulated)
            naming.restore(self.experiment.state())
            naming.trial_label = self.experiment.trial_label
            s.series = RecordingSeries(length, opts.repeat_count, path,
                                       lambda: naming.claim_file(trial, save_metadata=False))
            start = self.acquisition.next_index
            end = start + length * opts.repeat_count
        self.recording.begin(s, start, end)
        if mode == "repeated":
            if self._repeat is None:
                self._repeat = {"remaining": max(0, opts.repeat_count - 1), "session": s, "due": None,
                                "trial": trial}
            else:
                self._repeat["session"] = s
        self.add_event("Recording started", path.name, internal=True)

    def stop_recording(self, reason: str = "user") -> None:
        self._repeat = None
        s = self.recording.stop(reason)
        if s is not None:
            self.add_event("Recording stopped", s.name, internal=True)

    # ==================================================================
    # Protocols
    # ==================================================================
    def run_protocol(self, protocol: Protocol) -> str:
        self._check_disk(force=True)
        self.protocols.pre_record_s = self.record_options.pre_record_s
        self.protocols.post_record_s = self.record_options.post_record_s

        def create_session(proto: Protocol, snap: dict):
            path = self.experiment.claim_file(proto.trial_type)
            return self.recording.create(path, "protocol", "protocol",
                                         self._metadata_snapshot("protocol", proto),
                                         {"trial_type": proto.trial_type, "trial_label": self.experiment.trial_label,
                                          "protocol_name": proto.name})
        try:
            run = self.protocols.start(protocol, self.monitoring, self.disk_free, create_session)
        except ProtocolError as exc:
            raise WorkstationError(str(exc)) from exc
        except Exception as exc:  # file creation and similar
            raise WorkstationError(f"Protocol not started: {exc}") from exc
        return run.run_id

    def stop_protocol(self) -> None:
        self._sweep_auto = None
        self.protocols.stop("user")

    def run_sweep_current(self, channel_id: str) -> str:
        if self._sweep_auto is not None:
            raise WorkstationError("An automatic sweep is running. Stop it first.")
        index = self.sweep.index
        run_id = self.run_protocol(self.sweep.protocol(channel_id))
        self._sweep_runs[run_id] = index
        return run_id

    def _run_sweep_item(self, auto: dict) -> str:
        from ..protocols.models import step_trial
        st, i = auto["settings"], auto["index"]
        p = step_trial(auto["channel"], auto["values"][i], st.duration, st.return_value, st.shape,
                       record=st.record, trial_type=st.trial_type, index=i + 1)
        run_id = self.run_protocol(p)
        self._sweep_runs[run_id] = i
        auto["run_id"] = run_id
        return run_id

    def start_sweep_auto(self, channel_id: str) -> None:
        """Run the selected and all following trials. Values and settings are frozen now; the panel
        cannot change them (or the trial index) until the sweep finishes or is stopped."""
        import copy as _copy
        if self._sweep_auto is not None:
            raise WorkstationError("An automatic sweep is already running.")
        auto = {"channel": channel_id, "values": list(self.sweep.values), "index": self.sweep.index,
                "settings": _copy.deepcopy(self.sweep.settings), "due": None, "run_id": None}
        self._run_sweep_item(auto)
        self._sweep_auto = auto

    @property
    def sweep_auto_running(self) -> bool:
        return self._sweep_auto is not None

    def cancel_sweep_auto(self) -> None:
        self._sweep_auto = None

    # ==================================================================
    # Safety
    # ==================================================================
    def stop_all(self) -> None:
        """Stop protocol, end recording, return outputs to safe values and disarm."""
        self._sweep_auto = None
        self._repeat = None
        if self.monitoring:
            self.protocols.safety_stop("stop all")
        self.recording.stop("stop all")
        self.add_event("Stop all", "Protocol and recording stop requested; safe output requested", internal=True)

    def _on_acquisition_stopped(self, _topic, payload) -> None:
        if self.acquisition.cleanup_warning:
            msg = self.acquisition.cleanup_warning
            self.last_error = f"{self.acquisition.error or ''} {msg}".strip()
            log.error(self.last_error)
            self.add_event("Safe output not confirmed", msg, self.sample_index, internal=True)
            if not payload["error"]:
                self.bus.publish("safety.unconfirmed", msg)

    def _on_acquisition_error(self, _topic, payload) -> None:
        msg = payload.get("message", "Acquisition error")
        self.last_error = msg
        self._sweep_auto = None
        self._repeat = None
        self.output.fault()
        self.protocols.fail(msg, payload["sample"])
        self.recording.force_finish("hardware error")
        # Only the UI thread may switch profiles. An in-flight manual edit
        # must finish against the same pair of profiles it started with.
        if self._manual is not None:
            self.restore_pending = True
        self.monitoring = False
        self._deferred.append(("event", "Hardware error", msg, payload.get("sample")))
        self.bus.publish("monitoring", False)

    def _on_recording_error(self, _topic, payload) -> None:
        s = payload.get("session")
        run = self.protocols.run
        if run and run.state.active and (run.session is s or run.marked_session is s):
            self.protocols.stop("recording error", run_id=run.run_id)
        self._deferred.append(("event", "Recording problem", payload.get("message", ""), None))

    def _on_output_changed(self, _topic, payload) -> None:
        label = f"{payload['name']} → {payload['value']:g} {payload['unit']} ({payload['source']})"
        self.recording.add_marker(payload["sample"], "output_change", label,
                                  {"channel": payload["channel"], "value": payload["value"]})
        self._deferred.append(("event", "Output changed", label, payload["sample"]))

    def _on_protocol_state(self, _topic, run) -> None:
        if run.state == ProtocolState.RUNNING:
            where = f" → {run.recording_name}" if run.recording_name else ""
            self._deferred.append(("event", "Protocol started", f"{run.protocol.name}{where}", run.start_sample))

    def _on_recording_finished(self, _topic, s) -> None:
        self._deferred.append(("recording_finished", s))

    # ==================================================================
    # Events & housekeeping
    # ==================================================================
    def file_note_target(self) -> NoteTarget | None:
        exp = self.experiment
        folder = exp.folder()
        key = (folder.parent, exp.experiment_id)
        session = self.recording.last_session
        if session is not None:
            path = session.path  # physical file already opened by the writer, including a rotated segment
            md = json.loads(session.writer.root_props["metadata_json"])
            context = md.get("media") or {}
            target = NoteTarget(path, context.get("experiment") or md.get("experiment", {}).get("id") or "Experiment",
                                int(context.get("pipette") or md.get("pipette", {}).get("number") or 1))
            self._last_note_targets[(path.parent.parent, target.experiment)] = target
            if self.recording.active is session:
                return target
        if key not in self._last_note_targets:
            self._last_note_targets[key] = latest_saved_recording(folder, exp.experiment_id, exp.pipette)
        return self._last_note_targets[key]

    def save_file_note(self, target: NoteTarget, text: str) -> None:
        event = self.experiment.set_file_note(target, text)
        if event is not None:
            self.bus.publish("event.added", event)

    def add_event(self, kind: str, description: str = "", sample: Optional[int] = None,
                  internal: bool = False, extra_info: Optional[dict] = None) -> dict:
        if sample is None and self.monitoring:
            sample = self.acquisition.next_index
        rec = self.recording.active
        extra = {"source": "system" if internal else "user"}
        if extra_info:
            extra.update(extra_info)
        filename = rec.name if rec else None
        if rec and rec.series and rec.start_sample is not None and sample is not None:
            filename = rec.series.path_at(rec.series.index(sample - rec.start_sample)).name
        ev = self.experiment.add_event(kind, description, sample, filename, extra)
        if rec is not None and not internal:
            self.recording.add_marker(sample, "event", kind, {"description": description, "event_id": ev["id"]})
        self.bus.publish("event.added", ev)
        return ev

    def flush_stage_events(self):
        trace = self.recording.stage_trace
        if not isinstance(trace, StageBuffer):
            return
        for row, axis, previous, value in trace.position_changes():
            stamp = row[0]
            sample = None
            filename = None
            rec = self.recording.last_session
            if rec and rec.stage_trace is trace and rec.first_wall is not None:
                relative = math.floor((stamp - rec.first_wall) * rec.rate)
                index = rec.start_sample + relative
                if relative >= 0 and (rec.end_sample is None or index < rec.end_sample):
                    sample = index
                    filename = rec.path.name
                    if rec.series:
                        filename = rec.series.path_at(rec.series.index(relative)).name
            if sample is None and self.monitoring and stamp >= self.acquisition.start_wall:
                sample = round((stamp - self.acquisition.start_wall) * self.profile.sample_rate)
            extra = {"source": "system", "axis": axis, "previous_um": previous, "position_um": value,
                     "wall_time": datetime.fromtimestamp(stamp, timezone.utc).astimezone().isoformat(timespec="milliseconds")}
            if len(row) >= 7:
                extra.update(reader_session=row[5], reader_sequence=row[6])
            if len(row) == 8:
                extra["sicm_unix_time"] = row[7].source_time
                if math.isfinite(row[7].offset):
                    extra.update(sicm_minus_daq_s=row[7].offset, clock_half_delay_s=row[7].half_delay)
            event = self.experiment.add_event(f"{axis} changed", f"{previous:g} → {value:g} µm",
                                              sample, filename, extra)
            self.bus.publish("event.added", event)

    def _check_disk(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._disk_checked < 5:
            return
        self._disk_checked = now
        p = self.experiment.data_root
        while not p.exists() and p != p.parent:
            p = p.parent
        try:
            du = shutil.disk_usage(p)
            self.disk_free, self.disk_total = du.free, du.total
        except OSError:
            self.disk_free = self.disk_total = None

    def _check_journal(self) -> None:
        """Retry event-log entries that could not be written, and tell the UI when the count changes."""
        exp = self.experiment
        waiting = exp.retry_unsaved() if exp.unsaved_entries else 0
        if waiting != self._journal_unsaved:
            recovered = self._journal_unsaved if not waiting else 0
            self._journal_unsaved = waiting
            self.bus.publish("journal.unsaved", {"count": waiting, "message": exp.journal_error,
                                                 "recovered": recovered})

    def poll(self) -> None:
        """Housekeeping on the UI thread (~10 Hz). Nothing time-critical happens here."""
        if self.restore_pending:
            self._restore_manual()
        if self.last_error == STOP_PENDING and not self.acquisition.worker_alive:
            self.last_error = self.acquisition.cleanup_warning or self.acquisition.error or ""
            self.add_event("DAQ cleanup finished", self.last_error or "DAQ tasks released", internal=True)
        self.flush_stage_events()
        self._check_disk()
        self._check_journal()
        while self._deferred:
            item = self._deferred.popleft()
            if item[0] == "event":
                _, kind, desc, sample = item
                self.add_event(kind, desc, sample, internal=True)
            elif item[0] == "recording_finished":
                s = item[1]
                try:
                    register_session(s)
                except (sqlite3.Error, OSError) as exc:
                    self.last_error = f"Could not index {s.name}: {exc}"
                    log.exception(self.last_error)
                self.bus.publish("ui.recording_finished", s)
                rep = self._repeat
                if rep and rep.get("session") is s:
                    if rep["remaining"] > 0 and s.status == "completed" and s.stop_reason == "":
                        rep["due"] = time.time() + self.record_options.interval_s
                    else:
                        self._repeat = None
        while self.protocols.finished_runs:
            run = self.protocols.finished_runs.popleft()
            self._run_history.append(run)
            self.experiment.log_protocol_run({
                "run_id": run.run_id, "name": run.protocol.name, "state": run.state.value,
                "start_sample": run.start_sample, "end_sample": run.end_sample,
                "recording": run.recording_name, "message": run.message, "protocol": run.snapshot})
            self.add_event(f"Protocol {run.state.value.lower()}", run.protocol.name, run.end_sample, internal=True)
            executed = self._sweep_runs.pop(run.run_id, None)
            if executed is not None and run.state == ProtocolState.COMPLETED:
                self.sweep.completed.add(executed)
            auto = self._sweep_auto
            if auto and auto.get("run_id") == run.run_id:
                if run.state == ProtocolState.COMPLETED and auto["index"] + 1 < len(auto["values"]):
                    auto["index"] += 1
                    self.sweep.index = auto["index"]
                    auto["due"] = time.time() + auto["settings"].interval
                else:
                    self._sweep_auto = None
            if executed is not None:
                self.bus.publish("sweep.changed", self.sweep)
        now = time.time()
        auto = self._sweep_auto
        if auto and auto.get("due") and now >= auto["due"] and not self.protocols.active:
            try:
                auto["due"] = None
                self._run_sweep_item(auto)
            except WorkstationError as exc:
                self._sweep_auto = None
                self.bus.publish("ui.error", f"Automatic sweep stopped: {exc}")
        rep = self._repeat
        if rep and rep.get("due") and now >= rep["due"] and self.recording.active is None and self.monitoring:
            rep["remaining"] -= 1
            rep["due"] = None
            try:
                self.start_recording(rep["trial"])
            except WorkstationError as exc:
                self._repeat = None
                self.bus.publish("ui.error", f"Repeated recording stopped: {exc}")

    def status(self) -> dict:
        acq = self.acquisition
        rec = self.recording.active
        run = self.protocols.run
        return {
            "monitoring": self.monitoring,
            "simulated": self.simulated,
            "sample_index": acq.next_index,
            "rate": self.profile.sample_rate,
            "n_inputs": len(self.profile.inputs()),
            "input_fill": acq.stats.get("input_fill", 0.0),
            "saturated": acq.stats.get("saturated", set()),
            "armed": self.output.armed,
            "recording": rec,
            "protocol": run,
            "disk_free": self.disk_free,
            "error": self.last_error,
        }

    def shutdown(self) -> None:
        try:
            self.stop_monitoring("application closed")
        except Exception:
            log.exception("Shutdown failed")
        waiting = self.experiment.retry_unsaved(force=True)
        if waiting:
            log.error("%d event or protocol log entries were never written to the data folder (%s). "
                      "They are in unsaved-journal-entries.jsonl in the program log folder.",
                      waiting, self.experiment.journal_error)
