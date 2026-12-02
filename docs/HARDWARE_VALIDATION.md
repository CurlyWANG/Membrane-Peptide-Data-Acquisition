# Hardware validation checklist (PCI-6281 + Axopatch 200B)

Do these in order on the lab PC before any experiment. Never connect a sample for steps 1–6. Record results
(date, operator, values) in the lab notebook. Only after step 3 passes, tick "AI/AO synchronization verified"
in Hardware configuration.

1. **Discovery.** Hardware configuration → Backend NI-DAQmx → Scan. Device name, product (PCI-6281), serial and
   channel lists appear. Without the driver an explicit message is shown and Simulation is not substituted.
2. **Channel check.** Configure inputs/outputs to match the actual wiring; Check must report no problems.
3. **AI/AO loopback (synchronization).** Wire AO0 → AI0 (and AI1) directly, no amplifier. Scale 1, unit V.
   Run a Custom protocol: Hold 0 V 0.1 s, Hold 1 V 0.1 s, Hold 0 V 0.1 s with Record on. Open the file in the
   Data viewer: the `Raw` step edge must sit at `file_sample` of the `protocol_start` marker + fixed offset.
   Note the offset (expected 0–1 samples); repeat 10× — the offset must never change. Repeat with AI1 to see
   multiplexer skew.
4. **Output return.** Arm, set 1 V, Stop all → output returns to the safe value within the lead time; stop
   monitoring → DMM reads the safe value. Disarm during a protocol → safe value.
5. **Voltage scaling.** With the Axopatch connected to a model cell, apply +100 mV via Bias; confirm Vm on the
   amplifier display and on the 10 Vm output equals 100 mV (validates the 10:1 command factor).
6. **Current scaling.** Model cell or known resistor (e.g. 1 GΩ): 100 mV step → 100 pA. Check at α = 1, 10, 100
   and β = 1, 0.1.
7. **Protocol sample boundaries.** 2 s step at 50 kS/s with Record on → file has exactly 100,000 samples per
   channel and the Command channel matches the protocol preview.
8. **Multichannel sampling.** 4 inputs at 50 kS/s (200 kS/s aggregate) run 10 min without errors.
9. **Long recording.** 1 h continuous recording at 50 kS/s: `file_status = completed`, `integrity = ok`,
   sample count = duration × rate, no "Output buffer margin" warnings. Check disk throughput.
10. **Error handling.** Unplug nothing; instead use a bad configuration (e.g. wrong device name) and confirm an
    explicit error. Fill a small USB disk during recording to confirm the disk-error path.

Simulation mode never counts as validation of steps 3–10.
