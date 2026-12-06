"""Compact evidence rows for the experiment and pipette overviews."""
from dataclasses import dataclass
from datetime import datetime
import math
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from .language import Phrase, h, ui
from .observations import clock


WORDS = {
    "裸管电阻": "Bare pipette R", "成膜后电阻": "Post-formation R", "EP 击穿": "EP breakdown",
    "起始电阻": "Initial R", "最高电阻": "Maximum R", "历史 BV": "Historical BV",
    "有膜": "Membrane present", "无膜": "No membrane", "未击穿": "No breakdown",
    "膜已破": "Ruptured membrane", "成膜": "Membrane formed", "饱和": "saturated",
    "前一 I–V": "preceding I–V", "阶梯": "Staircase", "扫描": "Sweep", "保持": "Hold",
    "多电压": "Voltage range", "中位": "median", "级": "steps",
}
STATUS = {"no_electroporation": ("未检出电穿孔", "No electroporation detected"),
          "no_membrane": ("无膜", "No membrane"), "needs_review": ("待复核", "Needs review"),
          "unsupported_protocol": ("协议不适用", "Unsupported protocol")}
KINDS = {"Cell changed": "更换 Cell", "New pipette": "更换 Pipette", "Membrane formed": "成膜",
         "Membrane breakdown": "膜击穿", "Output changed": "输出变化", "Voltage changed": "电压变化",
         "Motor Z changed": "Motor Z", "Piezo Z changed": "Piezo Z", "Protocol started": "协议开始",
         "Protocol completed": "协议结束", "Pipette immersed": "管尖浸入", "Peptide added": "加入肽"}


def localized(value):
    zh = str(value)
    en = zh
    for key, other in WORDS.items():
        en = en.replace(key, other)
    return ui(zh, en) if en != zh else h(zh)


def is_bare(f):
    return bool(re.search(r"\bbare\b|裸管", " ".join(str(f.get(k, "")) for k in ("filename", "trial_label", "note")), re.I))


def result_parts(f):
    obs = f.get("observations", {})
    parts = []
    if obs.get("historical_resistance"):
        parts.append(ui("历史 R", "Historical R")+" "+h(obs["historical_resistance"]))
    if obs.get("resistance"):
        label = ui("裸管 R", "Bare R") if is_bare(f) else "R"
        if obs.get("after_formation") and not is_bare(f):
            label = ui("成膜标记后 R", "R after formation marker")
        parts.append(label+" "+h(obs["resistance"]))
    if obs.get("membrane"):
        parts.append(localized(obs["membrane"]))
    if obs.get("marked_bv"):
        parts.append(ui("标记击穿", "Marked breakdown")+" "+h(obs["marked_bv"]))
    threshold = obs.get("ep_threshold")
    if threshold == "below":
        parts.append(ui("未达 1 nA", "Below 1 nA"))
    elif threshold:
        parts.append(ui("1 nA 阈值", "1 nA crossing")+" "+h(threshold))
    if obs.get("breakdown"):
        value = str(obs["breakdown"])
        parts.append(("BV " if "mV" in value else "")+localized(value))
    if f.get("classification"):
        status = f["classification"]
        parts.append("EP V3 · "+ui(*STATUS.get(status, (status, status))))
    if obs.get("command_range"):
        parts.append("Vcmd "+h(obs["command_range"]))
    if obs.get("voltage"):
        parts.append(localized(obs["voltage"]))
    if obs.get("peak"):
        parts.append("Imax "+localized(obs["peak"]))
    if obs.get("median"):
        parts.append(ui("I 中位", "Median I")+" "+h(obs["median"]))
    if obs.get("protocol"):
        parts.append(h(obs["protocol"]))
    if obs.get("rms"):
        parts.append("RMS "+h(obs["rms"]))
    return parts


def compact_record(f):
    """Keep the decision-bearing measurement first; the linked row holds all metrics."""
    trial = f["trial"] or "TDMS"
    obs = f.get("observations", {})
    parts = result_parts(f)
    core = parts[:1]
    if trial == "IV" and obs.get("membrane"):
        core.append(localized(obs["membrane"]))
    elif trial == "IV" and obs.get("resistance") and obs.get("command_range"):
        core.append("Vcmd "+h(obs["command_range"]))
    elif trial == "EP" and (obs.get("breakdown") or obs.get("marked_bv") or obs.get("ep_threshold") or f.get("classification")):
        if obs.get("command_range"):
            core.append("Vcmd "+h(obs["command_range"]))
        elif obs.get("voltage"):
            core.append(localized(str(obs["voltage"]).split("（", 1)[0]))
    if not core:
        core = [h(f.get("trial_label") or Path(f["filename"]).stem)]
    if "duration" in f and (len(core) == 1 or trial not in ("IV", "EP")):
        core.append(f'{f["duration"]:.3g} s')
    return " · ".join([h(trial), *core])


def pipette_facts(pip, columns, cells, conditions, events):
    info = pip["info"]
    context = [h(", ".join(sorted(cells))), h(" · ".join(conditions))]
    measured = [localized(k)+" "+localized(v) for k, v in zip(columns, info.get("estimates", []))
                if v not in ("", "—", "-", None)]
    states = {e["kind"] for e in events if e["pip"] == pip["label"]}
    states.update(t["kind"] for f in pip["files"] for t in f.get("telemetry", []))
    for kind in ("Membrane formed", "Membrane breakdown"):
        if kind in states:
            context.append(ui(KINDS[kind]+"标记", kind+" marked"))
    if info.get("bare_resistance_mohm") not in ("", None):
        measured.append(ui("裸管电阻（登记）", "Registered bare R")+" "+h(info["bare_resistance_mohm"])+" MΩ")
    if info.get("resistance") not in ("", None):
        measured.append(ui("登记管阻", "Registered pipette R")+" "+h(info["resistance"])+" MΩ")
    if not info.get("estimates"):
        for name, key, match in (("裸管电阻", "resistance", is_bare),
                                 ("成膜后电阻", "resistance", lambda f: not is_bare(f) and (f.get("observations", {}).get("membrane") == "有膜" or f.get("observations", {}).get("after_formation"))),
                                 ("EP 击穿", "marked_bv", lambda f: f["trial"] == "EP")):
            vals = list(dict.fromkeys(str(f["observations"][key]) for f in pip["files"]
                                      if f.get("observations", {}).get(key) and match(f)))
            if vals:
                measured.append(localized(name)+" "+h(" / ".join(vals)))
        crossings = list(dict.fromkeys(f["observations"]["ep_threshold"] for f in pip["files"]
                                       if f.get("observations", {}).get("ep_threshold") not in (None, "below")))
        if crossings:
            measured.append(ui("EP 1 nA 阈值", "EP 1 nA crossing")+" "+h(" / ".join(crossings)))
    return [v for v in context if v], measured


@dataclass
class Entry:
    time: object
    target: str
    kind: str
    body: str
    tip: str = ""
    duration: float = 0
    pip: str = ""
    cell: str = ""
    explicit: str = ""
    inferred: bool = False


def timeline(pips, media, events, correction, colors):
    rows = []
    zones = [clock(f["stamp"]) for p in pips for f in p["files"] if f["stamp"]]
    zone = ZoneInfo(correction["timezone"]) if correction.get("timezone") else next(
        (d.tzinfo for d in zones if d and d.tzinfo), None)
    by_number = {str(p["number"]): p["label"] for p in pips}
    pip_targets = {p["label"]: p["id"] for p in pips}
    aliases = {key: f["id"] for p in pips for f in p["files"] for key in (f["id"], f.get("alias", f["id"]))}
    for i, m in enumerate(media):
        target = correction.get("photo_ids", {}).get(m["origin"], f'tl-photo-{m.get("index", i)}')
        label = ui("视频", "Video") if m["kind"] == "video" else ui("照片", "Photo")
        rows.append(Entry(m["time"], target, "照片", label+" · "+h(Path(m["name"]).stem),
                          m["name"], pip=by_number.get(str(m["pipette"]), ""), cell=m["cell"]))
    journal_ids, samples, positions = set(), set(), set()
    for e in events:
        target = aliases.get(e["target"], pip_targets[e["pip"]])
        kind = e.get("kind") or ""
        detail = e.get("text") or ""
        if kind == "Metadata changed" and "pipette.number" in [part.strip() for part in detail.split(",")]:
            kind = "New pipette"
            detail = " · ".join([e["pip"], *[part.strip() for part in detail.split(",") if part.strip() != "pipette.number"]])
        if kind in ("Motor Z changed", "Piezo Z changed"):
            if all(isinstance(e.get(k), (int, float)) and math.isfinite(e[k]) for k in ("previous_um", "position_um")):
                detail = f'{e["previous_um"]:g} → {e["position_um"]:g} µm'
            if (t := clock(e["stamp"])):
                positions.add((e["pip"], kind, detail, int(t.timestamp()*1000)))
        if e.get("event_id"):
            journal_ids.add(e["event_id"])
        if e.get("sample") is not None:
            samples.add((target, e["sample"], kind))
        label = ui(KINDS[kind], kind) if kind in KINDS else h(kind)
        body = " · ".join(v for v in (label, h(detail)) if v)
        rows.append(Entry(e["stamp"], target, "事件", body, pip=e["pip"], cell=str(e.get("cell") or ""),
                          explicit=kind))
    for p in pips:
        for f in p["files"]:
            trial = f["trial"] or "TDMS"
            cell = f.get("initial_cell") or p["info"].get("cell", "")
            body = compact_record(f)
            if not clock(f["stamp"]):
                body = h(p["label"])+" · "+body
            rows.append(Entry(f["stamp"], f["id"], trial, body, f["filename"],
                              f.get("duration", 0), p["label"], cell))
            obs = f.get("observations", {})
            if obs.get("transition"):
                rows.append(Entry(f["stamp"], f["id"], "膜", localized(obs["transition"])+" · "+h(obs.get("resistance", "")),
                                  inferred=True))
            for m in f.get("telemetry", []):
                kind = m["kind"]
                t = clock(m["stamp"])
                if m.get("event_id") in journal_ids or (f["id"], m.get("sample"), kind) in samples:
                    continue
                if kind in ("Motor Z changed", "Piezo Z changed") and t:
                    ms = int(t.timestamp()*1000)
                    if any((p["label"], kind, m["text"], ms+i) in positions for i in (-1, 0, 1)):
                        continue
                body = ui(KINDS.get(kind, kind), kind)+(" · "+h(m["text"]) if m["text"] else "")
                rows.append(Entry(m["stamp"], f["id"], "事件", body, f["filename"], pip=p["label"],
                                  cell=m["text"] if kind == "Cell changed" else "", explicit=kind))

    def sort_key(row):
        when = clock(row.time)
        return (when.timestamp() if when else math.inf, 0 if row.explicit in ("New pipette", "Cell changed") else 1)
    rows.sort(key=sort_key)
    result = []
    latest = None
    pip = cell = ""
    def line(entry, when):
        color = {"间隔": "#adb8c4", "更换": "#5d6977", "膜": "#c24138"}.get(entry.kind, colors.get(entry.kind, "#637185"))
        clock_text = when.strftime("%H:%M") if when else "—"
        chip = '<i class="chip">'+ui("推断", "Inferred")+'</i>' if entry.inferred else ""
        tip = f' title="{h(entry.tip)}"' if entry.tip else ""
        return (f'<li class="event-row"><a class="experiment-line" href="#{h(entry.target)}"{tip}>'
                f'<time class="lt" title="{h(when.isoformat() if when else "")}">{clock_text}</time>'
                f'<span class="ld" style="background:{color}"></span><span>{entry.body}{chip}</span></a></li>')
    for row in rows:
        t = clock(row.time)
        if t and zone and t.tzinfo:
            t = t.astimezone(zone)
        if t:
            ts = t.timestamp()
            if latest is not None and ts - latest > 1800:
                end = datetime.fromtimestamp(latest, t.tzinfo)
                mins, secs = divmod(round(ts-latest), 60)
                span = f"{mins} min"+(f" {secs} s" if secs else "")
                result.append(line(Entry(end, row.target, "间隔", ui("记录间隔", "Gap in records")+" · "+span,
                                         f"{end.isoformat()} → {t.isoformat()}"), end))
            latest = max(latest if latest is not None else ts, ts + row.duration)
            if row.pip and row.pip != pip and row.explicit != "New pipette":
                label = ui("换用", "Switched to") if pip else ui("首次记录", "First seen")
                result.append(line(Entry(t, row.target, "更换", label+" "+h(row.pip), inferred=True), t))
            if row.cell and row.cell != cell and row.explicit != "Cell changed":
                label = ui("更换 Cell", "Cell change") if cell else ui("首次记录", "First seen")
                value = h(cell+" → "+row.cell) if cell else h(row.cell)
                result.append(line(Entry(t, row.target, "更换", label+" · "+value, inferred=True), t))
            pip, cell = row.pip or pip, row.cell or cell
        result.append(line(row, t))
    return result
