# Changelog

## 1.0.0-alpha.3 — UI rebuilt after the reference layout

Top bar (Monitor, Record, Stop, Zero Output, Run Protocol, Stop Protocol, AO readback + Arm, sampling rate,
display window, status), left navigation, session bar (experiment, pipette, trial type and number, operator,
date, notes), Live/History plot tools, Measured Values + Statistics, Microscope (watched NIS-Elements folder,
images copied into the pipette folder and logged), Event Log, bottom tabs (Quick Control panels, Protocol
Builder, Protocol Library, Recording, Metadata), detailed status bar. Blue voltage / purple current traces.

## 1.0.0-alpha.2 — performance fix

Problem: on a Retina Mac (M4 Max) the UI froze while monitoring. Measured: QPainter.drawLines 41 ms per
call, UI event loop late by 127 ms (median) to 532 ms, acquisition-thread gaps up to 190 ms.
Cause: trace pens of 1.2/1.6 px and a dashed command trace force Qt's slow stroking path.
Changes: cosmetic 1-px solid pens for all traces; 20 FPS plot refresh that skips frames without new data;
two grid tick levels instead of three; ring-buffer reads by slicing instead of fancy indexing; frequently
changing labels can no longer resize docks; the Record button no longer shows a running timer (status bar does).
The command trace is now solid (grey) instead of dashed.

## 1.0.0-alpha.1 — first runnable version

Added
- Modular core: hardware backends, Acquisition, Output, Recording and Protocol engines, Workstation facade.
- Simulation backend (membrane + series resistance + capacitance, stochastic pores, Bessel filter, noise,
  saturation, injectable DAQ error). Uses the same engines, UI and file format as real hardware.
- NI-DAQmx backend: device discovery, AI continuous + AO clocked by `ai/SampleClock` (not yet run on hardware).
- Configurable channels (physical channel, name, role, unit, scale/offset, range, terminal mode, plot row,
  colour, display/record, output limits and safe value) with validation (duplicates, differential pairs,
  DAQ range, device rate limits). Axopatch 200B / generic amplifier profile with derived scaling.
- Monitoring independent of Recording and Protocols. Manual, timed, repeated and protocol-linked recording;
  pre-/post-record; recording ownership rules; protocol markers in manual recordings.
- Protocols: Bias, I–V sweep, EP Step (manual / automatic), Voltage cycling, Function generator, segment
  builder with repeat, preview, library (save, duplicate, rename, delete, favourites, import/export), run
  snapshots in `protocol_runs.jsonl`.
- Streaming TDMS writer (raw DAQ volts + command as written, optional calibrated), incomplete/completed
  status, never overwrites; metadata snapshot, markers, sync method/status in every file.
- Experiment manager: metadata (experiment, pipette, electrolyte, lipid, peptide, custom), New pipette,
  per-type file counters, events log.
- Real-time measurements: command, voltage, current, RMS noise, peak-to-peak, ΔI and resistance from the
  last command step (transient excluded), apparent conductance.
- UI: dockable panels, live plots with peak-preserving decimation, freeze/history, cursors, event markers,
  light/dark theme, saved layout. Data viewer with on-demand reading and CSV export.
- 34 automated tests.
