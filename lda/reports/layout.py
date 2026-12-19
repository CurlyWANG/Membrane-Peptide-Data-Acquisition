"""HTML presentation for the LDA experiment report 1.0."""
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import json
import math
from pathlib import Path

from .language import Phrase, h, ui
from .observations import clock as stamp
from .timeline import localized, measurement_groups, pipette_facts, result_parts, timeline
from .curation import evidence_link, historical_table

VERSION = "1.0"
COLORS = {"IV": "#1F5FC8", "EP": "#B46A00", "DT": "#8E35CF", "照片": "#2E8B47", "事件": "#A94A48"}


LABELS = {
    "实验与结论": "Experiment & conclusions", "Pipette 总览": "Pipette overview",
    "待核实": "Items to verify", "重点数据": "Highlights", "记录与时间线": "Recordings & timeline",
    "处理与分析": "Processing & analysis", "全部照片与录像": "Photos & videos", "全部": "All",
    "有备注": "With notes", "已处理": "Processed", "待初筛": "Unreviewed", "优先回看": "Priority review",
    "保留": "Keep", "可跳过": "Skip", "电解液": "Electrolyte", "脂质": "Lipid",
    "肽": "Peptide", "放大器": "Amplifier", "已有处理结果": "Has processing results",
    "有实验期间备注": "Has acquisition notes", "模拟采集": "Simulated acquisition",
    "含模拟与实验录制": "Simulated and experimental recordings", "实验采集": "Experimental acquisition",
    "照片": "Photos", "事件": "Events",
}


def label_text(value):
    return ui(value, LABELS[value]) if value in LABELS else h(value)


def note_field(record):
    note, key = record["note"], record["id"]
    field = f'<div class="acq-note" data-recorded-note><span data-en="Acquisition note">实验期间备注</span>{h(note)}</div>' if note else ""
    return (f'<details class="file-notes"><summary><span data-en="Notes">备注</span><span class="excerpt"></span></summary><div class="note-body">{field}'
            f'<label data-en="Analysis note" for="note-{key}">分析备注</label><textarea id="note-{key}" rows="2" data-draft="file.{key}.note"></textarea>'
            '</div></details>')


def record_row(f, pip):
    trial, key = f["trial"], f["id"]
    color = COLORS.get(trial, "#637185")
    t = stamp(f["stamp"])
    clock = t.strftime("%H:%M:%S") if t else "—"
    modified = ('<div class="meta">' + ui("文件修改时间", "File modified") + " · " + h(f["modified"]) + "</div>") if f.get("modified") else ""
    if f.get("highlight"):
        flags = ui("重点", "Highlight")
    else:
        flags = ""
    verified = bool(f.get("verify") or f.get("issues"))
    if verified:
        flags += ui("待核实", "Verify")
    alias = f'<span id="{h(f["alias"])}"></span>' if f.get("alias") else ""
    evidence = " · ".join(result_parts(f))
    method = f.get("observations", {}).get("method")
    if method:
        evidence += " · "+h(method)
    return (f'<article class="row file{" hl" if f.get("highlight") else ""}{" has-note" if f["note"] else ""}" id="{key}" data-type="{h(trial)}" '
            f'data-origin="{h(f["origin"])}" data-verify="{str(verified).lower()}" data-pip="{h(pip)}">{alias}<time class="time">{clock}</time>'
            f'<span class="dot" style="background:{color}"></span>{f["spark"]}<div class="main"><div class="ttl">'
            f'<span class="badge" style="background:{color}">{h(trial or "TDMS")}</span><span class="fname">{f["link"]}</span></div>'
            f'{note_field(f)}<div class="meta">{" · ".join(h(part) for part in f["meta"])}</div>{modified}<div class="flags">{flags}</div></div>'
            f'<div class="record-metrics">{evidence}<small>{h(" · ".join(f["metrics"]))}</small></div></article>')


def draw_timeline(points):
    valid = []
    for start, duration, kind, target, text in points:
        dt = stamp(start)
        if dt:
            valid.append((dt.timestamp(), duration, kind, target, text))
    if not valid:
        return '<div class="sub" data-en="No timestamped records yet.">尚无带时间的记录。</div>'
    begin = min(x[0] for x in valid)
    end = max(x[0]+x[1] for x in valid)
    tz = next((stamp(t).tzinfo for t, *_ in points if stamp(t) and stamp(t).tzinfo), None)
    def y(t):
        return 29 + 310 * (t-begin)/max(1, end-begin)
    lanes = dict(zip(COLORS, (69, 117, 165, 213, 261)))
    shapes = [f'<text x="{x}" y="13" text-anchor="middle" data-en="{LABELS.get(k,k)}">{k}</text>' for k,x in lanes.items()]
    for i in range(5):
        t = begin + (end-begin)*i/4
        shapes.append(f'<path d="M40 {y(t):.1f}h242" stroke="#e5e9ef"/>'
                      f'<text x="0" y="{y(t)+3:.1f}">{datetime.fromtimestamp(t,tz):%H:%M}</text>')
    for t, duration, kind, target, label in valid:
        x = lanes.get(kind, lanes["事件"])
        color = COLORS.get(kind, COLORS["事件"])
        symbol = (f'<rect x="{x-15}" y="{y(t):.1f}" width="30" height="{max(1.5,y(t+duration)-y(t)):.1f}" rx="1"/>'
                  if duration else f'<circle cx="{x}" cy="{y(t):.1f}" r="2.4"/>')
        shapes.append(f'<a href="#{h(target)}" fill="{color}"><title>{h(label)}</title>{symbol}</a>')
    return '<svg id="tlmap" viewBox="0 0 296 354" role="img" aria-label="采集时间线" data-en-aria-label="Acquisition timeline">'+''.join(shapes)+'</svg>'


def duration_text(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes} min"
    if minutes:
        return f"{minutes} min {seconds} s"
    return f"{seconds} s"


def clock_range(values):
    times = sorted((d for v in values if (d := stamp(v))), key=lambda d: d.timestamp())
    if not times:
        return ""
    fmt = "%H:%M" if times[0].date() == times[-1].date() else "%m-%d %H:%M"
    return f"{times[0]:{fmt}}–{times[-1]:{fmt}}"


def script_json(key, data, *, ascii_only=False):
    value = json.dumps(data, ensure_ascii=ascii_only, allow_nan=False).replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return f'<script type="application/json" id="{key}">{value}</script>'


def estimate_tables(pips, measurements, correction, sources):
    columns = correction.get("estimate_columns", [])
    curated, automatic, details = [], [], []

    def table(headers, rows):
        head = "".join(f'<th scope="col">{label}</th>' for label in headers)
        return f'<table><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>'

    def linked(f, value):
        return f'<a href="#{h(f["id"])}" title="{h(f["filename"])}">{value}</a>'

    for p in pips:
        info = p["info"]
        header = f'<th scope="row"><a href="#{h(p["id"])}">{h(p["label"])}</a></th>'
        if columns and info.get("estimates"):
            values = info["estimates"]
            cells = [localized(values[i]) if i < len(values) and values[i] else "—" for i in range(len(columns))]
            curated.append("<tr>"+header+"".join(f"<td>{v}</td>" for v in cells)+"</tr>")
        else:
            cells = []
            for key, entries in measurements[p["id"]].items():
                values = [linked(f, ui("未达", "Below") if v == "below" else h(v)) for f, v in entries]
                if key == "bare" and info.get("bare_resistance_mohm") not in (None, ""):
                    values.append(h(info["bare_resistance_mohm"])+" MΩ "+ui("（登记）", "(registered)"))
                cells.append("<td>"+(" / ".join(values) or "—")+"</td>")
            automatic.append("<tr>"+header+"".join(cells)+"</tr>")
        for f in p["files"]:
            estimate = h(f["estimate"])
            if not estimate and f.get("observations", {}).get("ep_threshold") == "below":
                estimate = ui("稳态电流未达 1 nA", "Steady current below 1 nA")
            if estimate:
                details.append("<tr>"+header+"<td>"+linked(f, h(f["filename"]))+"</td><td>"+estimate+"</td></tr>")

    parts = []
    if curated:
        parts.append(f'<p>{h(correction.get("estimate_method", ""))} {sources}</p>')
        parts.append(table(["Pipette", *map(localized, columns)], curated))
    if automatic:
        parts.append('<p>'+ui("成膜后电阻按成膜标记或已有膜状态判读归类。EP 1 nA 阈值为阶梯中稳态电流绝对值首次超过 1 nA 时的指令电压。",
                              "Post-formation resistance uses formation markers or reviewed membrane status. The EP threshold is the first staircase command voltage at which the absolute steady current exceeds 1 nA.")+'</p>')
        parts.append(table(["Pipette", localized("裸管电阻"), localized("成膜后电阻"),
                            ui("EP 击穿（标记）", "EP breakdown (marked)"),
                            ui("EP 1 nA 阈值（估计）", "EP 1 nA crossing (estimated)")], automatic))
    if details:
        parts.append('<details class="estimate-files"><summary>'+ui("逐文件估计", "Estimates by file")
                     +f' · {len(details)}</summary>'+table(["Pipette", ui("文件", "File"), ui("估计", "Estimate")], details)+'</details>')
    return "".join(parts) or ui("尚无可用估计。", "No estimates available.")


def media_gallery(media):
    groups = defaultdict(list)
    for item in media:
        when = stamp(item["time"])
        pipette = str(item["pipette"] or "")
        if pipette.isdigit():
            pipette = f"Pipette {int(pipette):02d}"
        heading = " · ".join(filter(None, (item["cell"], pipette)))
        filename = item["link"]
        preview = item["preview"]
        video = item["kind"] == "video"
        if item.get("missing"):
            preview = ui("录像文件缺失", "Video file missing") if video else ui("照片文件缺失", "Photo file missing")
            filename = h(item["name"])
        elif not preview:
            preview = ui("无法生成预览", "Preview unavailable")
        elif video:
            preview += '<span class="video-label">' + ui("录像", "Video") + '</span>'
        time = ""
        if when:
            detail = f'{when.isoformat(sep=" ")} · {item["source"]}'
            time = (f'<time datetime="{h(when.isoformat())}" title="{h(detail)}">'
                    f'{when:%Y-%m-%d %H:%M:%S}</time>')
        card = (f'<figure id="photo-{item["index"]}"><div class="media-preview">{preview}</div>'
                f'<figcaption><div class="media-name">{filename}</div>{time}</figcaption></figure>')
        groups[heading].append((when.timestamp() if when else math.inf, item["name"], card))

    parts = []
    for heading, cards in groups.items():
        label = h(heading) if heading else ui("实验媒体", "Experiment media")
        parts.append(f'<h3 class="media-group">{label}</h3><div class="photos">'
                     + "".join(card for _, _, card in sorted(cards)) + "</div>")
    return "".join(parts) or ui("暂无登记的媒体。", "No media registered.")


def render_page(name, md, pips, events, processing, media, issues, logs, protocols, psd, projection, *,
                correction, root, canonical, inherited, projection_uri, photo_indices, notebook_root, recording_conditions):
    exp = md.get("experiment") or {}
    files = [f for p in pips for f in p["files"]]
    media_by_pip = defaultdict(list)
    points, review, groups = [], [], []
    valid_ids = {f["id"] for f in files}
    origins = {f["origin"] for f in files}
    cells = {m["cell"] for m in media if m["cell"]}
    pips_by_number = {str(p["number"]): p["id"] for p in pips}
    pips_by_label = {p["label"]: p["id"] for p in pips}
    for i, m in enumerate(media):
        n = m.get("index", i)
        key = f"photo-{n}"
        target = correction.get("photo_ids", {}).get(m["origin"], f"tl-photo-{n}")
        when = stamp(m["time"])
        location = m["cell"] or (f'P{int(m["pipette"]):02d}' if str(m["pipette"]).isdigit() else "—")
        media_type = "VIDEO" if m["kind"] == "video" else "PH"
        row = (f'<div class="row photo" id="{h(target)}" data-type="{media_type}"><time class="time">{when.strftime("%H:%M") if when else "—"}</time>'
               f'<span class="dot photo-dot"></span><a class="photo-thumb" href="#{key}" aria-label="{h(m["name"])}"></a><div class="main">'
               f'<a href="#{key}">{h(m["name"])}</a><div class="meta">{h(location)} · {h(m["source"])}</div></div></div>')
        media_by_pip[pips_by_number.get(str(m["pipette"]))].append((m["time"], row))
        points.append((m["time"], 0, "照片", target, m["name"]))

    conclusion_link = '<a href="#experiment-conclusion" data-en="Write conclusion ↑">写本次结论 ↑</a>'
    def group(key, label, description, rows, alias=""):
        rows.sort(key=lambda item: stamp(item[0]).timestamp() if stamp(item[0]) else math.inf)
        old_id = f'<span id="{h(alias)}"></span>' if alias else ""
        return (f'<details class="pip" id="{key}"><summary>{old_id}<b>{label}</b><span class="pmeta">{description}</span></summary>'
                f'<div class="pip-tools"><a href="#pips">{ui("回总览 ↑","Overview ↑")}</a>　{conclusion_link}</div>'
                f'<div class="rows">{"".join(row for _, row in rows)}</div></details>')

    if media_by_pip[None]:
        groups.append(group("media-unassigned", ui("实验照片", "Experiment photos"), "", media_by_pip[None]))
    measurements = {p["id"]: measurement_groups(p["files"]) for p in pips}
    for p in pips:
        label, key, info = h(p["label"]), p["id"], p["info"]
        pcs = {x for f in p["files"] for x in f["cells"]}
        if info.get("cell"):
            pcs.add(info["cell"])
        pcs.update(m["cell"] for m in media if m["cell"] and str(m["pipette"]) == str(p["number"]))
        cells.update(pcs)
        conditions = sorted({str(f["lipid"]) for f in p["files"] if f["lipid"]})
        if not conditions and (lipid := info.get("lipid") or (md.get("lipid") or {}).get("type")):
            conditions.append(str(lipid))
        if info.get("peptide"):
            conditions.append(str(info["peptide"]))
        trials = Counter(f["trial"] for f in p["files"])
        opts = ''.join(f'<option value="{v}" data-en="{LABELS[v]}">{v}</option>' for v in ("待初筛","优先回看","保留","可跳过"))
        legacy_id = info.get("legacy_id", "")
        mark = legacy_id.replace("pip", "p") if legacy_id else key
        mark_key = f"{mark}.flag" if legacy_id else f"{key}.mark"
        times = clock_range(f["stamp"] for f in p["files"])
        context, measured = pipette_facts(p, correction.get("estimate_columns", []), pcs, conditions, events, measurements[key])
        key_facts = " · ".join(measured)
        review.append(f'<tr><th scope="row"><a class="pip-link" href="#{key}">{label} ↗</a><small>{times or "—"}</small></th>'
                      f'<td>{h(", ".join(sorted(pcs))) or "—"}<small>{h(" · ".join(conditions)) or "—"}</small></td>'
                      f'<td class="pip-measures">{key_facts or "—"}</td><td>{len(p["files"])}<small>{trials["IV"]} / {trials["EP"]} / {trials["DT"]}</small></td>'
                      f'<td><select class="flag-select" aria-label="{label} 初筛标记" data-en-aria-label="{label} review flag" data-draft="{mark_key}">{opts}</select></td>'
                      f'<td><input class="brief" aria-label="{label} 简述" data-en-aria-label="{label} summary" data-draft="{mark}.brief" placeholder="写一句判断依据" data-en-placeholder="Brief reason for your assessment"></td></tr>')
        rows = media_by_pip[key]
        for change in p.get("corrections", ()):
            when = stamp(change.get("wall_time"))
            at = when.strftime("%Y-%m-%d %H:%M:%S") if when else "—"
            old, new = change["old_name"], change["new_name"]
            message = ui(f"文件夹名已于 {at} 由 {old} 改为 {new}，此前录的文件内部和文件名仍记原条件。",
                         f"Folder renamed on {at} from {old} to {new}. Earlier files and their names retain the original conditions.")
            rows.append((change.get("wall_time"), f'<div class="meta">{message}</div>'))
        for f in p["files"]:
            rows.append((f["stamp"], record_row(f, p["label"])))
            points.append((f["stamp"], f.get("duration", 0), f["trial"], f["id"], f["filename"]))
        description = " · ".join(v for v in (f'{len(p["files"])} TDMS', h(info.get("program")), *context, *measured) if v)
        groups.append(group(key, label, description, rows, legacy_id))

    aliases = {f["alias"]: f["id"] for f in files if f.get("alias")}
    for e in events:
        target = aliases.get(e["target"], e["target"] if e["target"] in valid_ids else pips_by_label[e["pip"]])
        title = " · ".join(str(x) for x in (e["kind"],e["text"]) if x)
        points.append((e["stamp"], 0, "事件", target, title))
    event_html, event_count = timeline(pips, media, events, correction, COLORS)
    journals = ('<details class="journal-links"><summary data-en="Raw logs">原始日志</summary>'+''.join(f'<div>{a}</div>' for a in logs)+'</details>') if logs else ""
    history = historical_table(correction, pips, issues)
    hist_count = sum(c["origin"] in origins for c in correction.get("classifications", []))
    saves = sum(e.get("kind", "save") == "save" for e in processing)
    photo_count = sum(m["kind"] != "video" for m in media)
    nav = [('top','实验与结论'), ('pips','Pipette 总览'), ('check','待核实'), ('tl','记录与时间线'),
           *((p["id"],p["label"]) for p in pips), ('proc','处理与分析'), ('photos','全部照片与录像')]
    counts = {"check":str(len(issues)), "proc":f'<span id="proc-nav-count">{saves}</span>', "photos":str(len(media))}
    nav = ''.join(f'<a href="#{h(k)}" class="{"sub" if k.startswith("pip-") else ""}">{label_text(v)}'
                  + (' · '+counts[k] if k in counts else '') + '</a>' for k,v in nav)
    warn_rows = []
    for issue in issues:
        text = issue.zh if isinstance(issue, Phrase) else str(issue)
        source = next((f for f in files if text.startswith(f["filename"] + " ·")), None)
        jump = f' <a href="#{h(source["id"])}">↗</a>' if source else ""
        warn_rows.append(f'<li>{h(issue)}{jump}</li>')
    warn = ''.join(warn_rows) or f'<li>{ui("暂无待核实项。","No outstanding items.")}</li>'
    facts = []
    for label, group_name, fields in [('电解液','electrolyte',('concentration','composition','ph')),('脂质','lipid',('type','concentration','solvent')),
                                      ('肽','peptide',('type','concentration','unit')),('放大器','amplifier',('model','alpha','beta','filter'))]:
        obj = md.get(group_name) or {}
        values = [("pH " if k=="ph" else k+" " if k in ("alpha","beta") else "")+str(obj[k])
                  for k in fields if obj.get(k) not in (None,"") and not (k=="unit" and not obj.get("concentration"))]
        sub = h(obj["prepared"]) if obj.get("prepared") else ""
        if sub:
            sub = ui("配于", "Prepared") + " " + sub
        if group_name == "amplifier":
            sub = h(" / ".join(sorted({f["rate_label"] for f in files if f.get("rate_label")})))
        facts.append(f'<div><div class="lbl">{label_text(label) if label!="放大器" else ui("放大器 / 采集","Amplifier / acquisition")}</div>{h(" · ".join(values)) or "—"}<div class="lbl">{sub}</div></div>')
    trials = Counter(f["trial"] for f in files)
    total_time = sum(f.get("duration", 0) for f in files)
    length = duration_text(total_time) if any("duration" in f for f in files) else "—"
    if total_time and any("duration" not in f for f in files):
        length = "≥ " + length
    # Notebook also reads these eight values from static HTML, before JavaScript runs.
    kpis = [(len(pips),'Pipettes','Pipettes'),(len(cells) or '—','Cells','Cells'),(len(files),'TDMS 文件','TDMS files'),
            (f'{trials["IV"]} / {trials["EP"]} / {trials["DT"]}','IV / EP / 检测','IV / EP / DT'),
            (length,'总录制时长','Recorded duration'),(photo_count,'照片','Photos'),(saves,'处理保存','Processing saves'),(len(issues),'待核实','Items to verify')]
    stats = ''.join('<div class="kpi"><b'+(' id="npa-count"' if i==6 else '')+f'>{h(v)}</b><span>{zh}</span></div>' for i,(v,zh,en) in enumerate(kpis))
    sources = " · ".join(evidence_link(label, url) for label, url in correction.get("sources", {}).items())
    context = "".join(f'<p>{ui(*pair)}</p>' for pair in correction.get("context", []))
    if correction.get("summary"):
        context += f'<p>{h(correction["summary"])}</p>'
    if context or sources:
        context = f'<details class="legacy-context"><summary>{ui("实验条件与来源","Experiment conditions and sources")}</summary>{context}<small>{sources}</small></details>'
    table = estimate_tables(pips, measurements, correction, sources)
    estimates_html = f'<details class="auto-table"><summary>{ui("查看 I–V 电阻和 EP 击穿估计","View I–V resistance and EP breakdown estimates")}</summary><div class="overview-scroll">{table}</div></details>'
    details = (f'<details class="protocols"><summary data-en="Protocols &amp; PSD">协议与 PSD</summary>{protocols}{psd}</details>' if protocols or psd else '')
    filters = []
    for code, zh, en in [('全部','全部','All'),('HL','只看重点','Highlights'),('IV','IV','IV'),('EP','EP','EP'),('DT','检测','Detection'),('PH','照片','Photos'),('FLAG','有待核实','To verify'),('有备注','有备注','With notes'),('已处理','已处理','Processed')]:
        disabled = ' disabled' if code=='HL' and not any(f.get("highlight") for f in files) else ''
        filters.append(f'<button data-f="{code}" class="{"on" if code=="全部" else ""}"{disabled}>{ui(zh,en)}</button>')
    data = Path(__file__).parent
    css=(data/"report.css").read_text(encoding="utf-8")
    js=(data/"review.js").read_text(encoding="utf-8")
    date = correction.get("date") or exp.get("date") or ""
    programs = list(dict.fromkeys(str(p["info"]["program"]) for p in pips if p["info"].get("program")))
    times = clock_range(p[0] for p in points)
    if times and not any(f["stamp"] for f in files) and any(m["time"] for m in media):
        times = times + " (" + ui("照片", "photos") + ")"
    subtitle = " · ".join(v for v in [h(date),times,h(correction.get("timezone")),h(" / ".join(programs)),h(exp.get("operator"))] if v)
    draft = correction.get("draft_key") or sha256(json.dumps([name, exp.get("date","")],ensure_ascii=False).encode()).hexdigest()
    tags = {f["sim"] for f in files if f["sim"] is not None}
    mode = label_text("模拟采集" if tags=={True} else "含模拟与实验录制" if len(tags)>1 else "实验采集") if tags else ""
    identity = dict(name=name, folder=root.name, filename=canonical.name, export_root=root.as_posix(), recording=files[0]["origin"] if files else "")
    scripts = (script_json("report-root",notebook_root) + script_json("report-location", identity) + script_json("inherited-trace",inherited)
               + script_json("curation-seed", correction) + script_json("photo-index", photo_indices)
               + script_json("trace-seed",processing) + script_json("recording-conditions", recording_conditions, ascii_only=True))
    legend = ''.join(f'<span><i style="background:{c}"></i>{label_text(k)}</span>' for k,c in COLORS.items())
    return f'''<!doctype html><html lang="zh-CN" data-lda-report="{VERSION}" data-draft-key="{h(draft)}" data-legacy-draft="{h(correction.get("legacy_draft_key",""))}" data-experiment-zone="{h(correction.get("timezone",""))}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{h(name)} Report</title><style>{css}</style></head><body>
<header><div class="bar"><div class="logo" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M2 12h4l2-6 3 13 3-11 2 6 2-2h4" fill="none" stroke="white" stroke-width="1.7"/></svg></div><b data-en="LDA experiment report">LDA 实验报告</b><span class="sub">/ {h(root.parent.name)} / {h(root.name)}</span><small>{mode}</small><select id="report-language" aria-label="报告语言" data-en-aria-label="Report language"><option value="zh-CN">中文</option><option value="en">English</option></select><span id="draft-status" role="status"></span></div></header>
<div class="wrap"><nav aria-label="本页"><span class="h" data-en="On this page">本页</span>{nav}</nav><main><section class="pad" id="top"><div class="title-row"><h1>{h(name)}</h1><span class="sub">{subtitle}</span><a id="npa-launch" class="npa-launch" href="#npa-help" data-en="Open NPA to process data ↗">打开 NPA 处理数据 ↗</a></div>
<div class="concl"><label for="experiment-conclusion" data-en="Conclusions">本次结论</label><textarea id="experiment-conclusion" rows="2" data-draft="conclusion" placeholder="本次实验最重要的发现是什么？哪些记录值得回看？" data-en-placeholder="What did you find, and which recordings should you revisit?"></textarea></div>
<div class="grid4">{"".join(facts)}</div><div class="kpis">{stats}</div>{context}{("<p>"+h(exp["notes"])+"</p>") if exp.get("notes") else ""}</section>
<section id="pips"><div class="pad overview-head"><h2 data-en="Pipette overview">Pipette 总览</h2>{conclusion_link}</div><div class="overview-scroll"><table class="review-table"><thead><tr><th>Pipette</th><th>Cell<small>Lipid Membrane</small></th><th>{ui("电阻 / 击穿","Resistance / breakdown")}</th><th>{ui("文件数","Files")}<small>IV / EP / DT</small></th><th data-en="Review flag">初筛标记</th><th data-en="Summary">简述</th></tr></thead><tbody>{"".join(review)}</tbody></table></div>{estimates_html}</section>
<section id="check" class="warn"><h2>{ui("待核实","Items to verify")} · {len(issues)}</h2><ul>{warn}</ul></section>
<section id="tl"><div class="filters"><h2 data-en="Recordings &amp; timeline">记录与时间线</h2>{"".join(filters)}</div>{"".join(groups)}{details}</section>
<section id="proc" class="pad" data-history-count="{hist_count}"><div class="proc-heading"><div><h2 data-en="Processing &amp; analysis">处理与分析</h2><div class="proc-sub"><span id="result-summary"></span> <span id="npa-status"></span></div></div><div class="proc-tools"><button id="show-processing-log" data-en="Processing events">处理事件</button><button id="npa-sync" data-en="Refresh records">刷新记录</button></div></div><div id="npa-results"></div>{history}
<details id="npa-help" class="proc-help"><summary data-en="First use · Mac connector">首次使用 · Mac 连接设置</summary><p data-en="On a Mac, open the current LDA Report.app once and mount the experiment drive. New saves are recorded in Reports/Processing.">在 Mac 上打开一次新版 LDA Report.app，并连接实验数据盘。新保存的记录写入本实验的 Reports/Processing。</p></details></section>
<div id="inline-events"></div><section id="photos" class="pad"><h2 data-en="Photos &amp; videos">全部照片与录像</h2>{media_gallery(media)}</section></main>
<aside class="rail"><div class="rhead"><b data-en="Acquisition timeline">采集时间线</b><span class="sub">{times}</span></div>{draw_timeline(points)}<div class="legend">{legend}</div><div id="rail-events"><div id="event-console"><div class="event-tabs" role="group" aria-label="事件日志">
<button id="experiment-tab" aria-pressed="true">{ui("实验事件","Experiment events")} <span>{event_count}</span></button><button id="processing-tab" aria-pressed="false">{ui("处理事件","Processing events")} <span id="proc-event-count"></span></button></div>
<div id="experiment-panel" class="event-panel"><ol class="log">{"".join(event_html)}</ol>{journals}</div><div id="processing-panel" class="event-panel" hidden><small id="no-source-events" hidden>{ui("当前录制暂无处理事件", "No processing events for this recording")}</small><ol class="log" id="processing-log"></ol></div></div></div></aside></div>
<span id="processing-records-url" hidden data-src="{h(projection)}" data-detached-file="{h(projection_uri)}"></span>{scripts}<script>{js}</script></body></html>'''
