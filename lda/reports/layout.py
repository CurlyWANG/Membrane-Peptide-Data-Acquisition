"""HTML presentation for the LDA experiment report 1.0."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
from html import escape
import json
import math
from pathlib import Path

VERSION = "1.0"
COLORS = {"IV": "#1F5FC8", "EP": "#B46A00", "DT": "#8E35CF", "照片": "#2E8B47", "事件": "#A94A48"}


def h(value):
    return escape(str(value)) if value is not None else ""


def stamp(value):
    try:
        return datetime.fromtimestamp(value).astimezone() if isinstance(value, (int, float)) else datetime.fromisoformat(str(value))
    except (ValueError, OverflowError, OSError):
        return None


def note_field(record):
    note, key = record["note"], record["id"]
    field = f'<div class="acq-note" data-recorded-note><span>实验期间备注</span>{h(note)}</div>' if note else ""
    return (f'<details class="file-notes"><summary>备注<span class="excerpt"></span></summary><div class="note-body">{field}'
            f'<label for="note-{key}">分析备注</label><textarea id="note-{key}" rows="2" data-draft="file.{key}.note"></textarea>'
            '</div></details>')


def record_row(f, pip):
    trial, key = f["trial"], f["id"]
    color = COLORS.get(trial, "#637185")
    t = stamp(f["stamp"])
    clock = t.strftime("%H:%M:%S") if t else "—"
    return (f'<article class="row file{" has-note" if f["note"] else ""}" id="{key}" data-type="{h(trial)}" '
            f'data-origin="{h(f["origin"])}" data-pip="{h(pip)}"><time class="time">{clock}</time>'
            f'<span class="dot" style="background:{color}"></span>{f["spark"]}<div class="main"><div class="ttl">'
            f'<span class="badge" style="background:{color}">{h(trial or "TDMS")}</span><span class="fname">{f["link"]}</span></div>'
            f'{note_field(f)}<div class="meta">{h(" · ".join(f["meta"]))}</div><div class="flags"></div></div>'
            f'<div class="record-metrics">{h(" · ".join(f["metrics"]))}</div></article>')


def draw_timeline(points):
    valid = []
    for start, duration, kind, target, text in points:
        dt = stamp(start)
        if dt:
            valid.append((dt.timestamp(), duration, kind, target, text))
    if not valid:
        return '<div class="sub">尚无带时间的记录。</div>'
    begin = min(x[0] for x in valid)
    end = max(x[0]+x[1] for x in valid)
    def y(t):
        return 29 + 224 * (t-begin)/max(1, end-begin)
    lanes = dict(zip(COLORS, (69, 117, 165, 213, 261)))
    shapes = [f'<text x="{x}" y="13" text-anchor="middle">{k}</text>' for k,x in lanes.items()]
    for i in range(5):
        t = begin + (end-begin)*i/4
        shapes.append(f'<path d="M40 {y(t):.1f}h242" stroke="#e5e9ef"/>'
                      f'<text x="0" y="{y(t)+3:.1f}">{datetime.fromtimestamp(t):%H:%M}</text>')
    for t, duration, kind, target, label in valid:
        x = lanes.get(kind, lanes["事件"])
        color = COLORS.get(kind, COLORS["事件"])
        symbol = (f'<rect x="{x-15}" y="{y(t):.1f}" width="30" height="{max(1.5,y(t+duration)-y(t)):.1f}" rx="1"/>'
                  if duration else f'<circle cx="{x}" cy="{y(t):.1f}" r="2.4"/>')
        shapes.append(f'<a href="#{h(target)}" fill="{color}"><title>{h(label)}</title>{symbol}</a>')
    return '<svg id="tlmap" viewBox="0 0 296 264" role="img" aria-label="采集时间线">'+''.join(shapes)+'</svg>'


def render_page(name, md, pips, events, processing, media, issues, logs, protocols, psd, projection):
    exp = md.get("experiment") or {}
    files = [f for p in pips for f in p["files"]]
    ids = {f["id"] for f in files}
    origins = {r.get("origin") for r in processing if r.get("outputs")}
    files_by_pip = {p["label"]:p["id"] for p in pips}
    review, groups, top, points = [], [], [], []
    for p in pips:
        label, key = h(p["label"]), p["id"]
        cells = {x for f in p["files"] for x in f["cells"]}
        cells.update(m["cell"] for m in media if m["cell"] and str(m["pipette"]) == str(p["number"]))
        lipids = sorted({str(f["lipid"]) for f in p["files"] if f["lipid"]})
        trials = Counter(f["trial"] for f in p["files"])
        opts = ''.join(f'<option>{v}</option>' for v in ("待初筛","优先回看","保留","可跳过"))
        review.append(f'<tr><td><a href="#{key}">{label}</a></td><td>{h("、".join(sorted(cells))) or "—"}'
                      f'<small>{h("、".join(lipids)) or "—"}</small></td><td>{len(p["files"])}'
                      f'<small>{trials["IV"]} / {trials["EP"]} / {trials["DT"]}</small></td>'
                      f'<td><select class="flag-select" aria-label="{label} 初筛标记" data-draft="{key}.mark">{opts}</select></td>'
                      f'<td><input class="brief" aria-label="{label} 简述" data-draft="{key}.brief" placeholder="写一句判断依据"></td></tr>')
        rows = []
        for f in p["files"]:
            rows.append(record_row(f, p["label"]))
            points.append((f["stamp"],f.get("duration",0),f["trial"],f["id"],f["filename"]))
            if f["note"] or f["origin"] in origins:
                reason = "已有处理结果" if f["origin"] in origins else "有实验期间备注"
                top.append(f'<a class="card" href="#{f["id"]}">{f["spark"]}<span>{label} · {h(f["filename"])}<small>{reason}</small></span></a>')
        groups.append(f'<details class="pip" id="{key}"><summary><b>{label}</b><span class="pmeta">'
                      f'{len(rows)} 个文件 · {h(p["info"].get("program",""))}</span></summary><div class="rows">{"".join(rows)}</div></details>')
    photos = []
    for i, m in enumerate(media):
        key = f"photo-{i}"
        photos.append(f'<figure id="{key}">{m["preview"]}<figcaption>{h(m["cell"])} · {h(m["kind"])}<br>{m["link"]}</figcaption></figure>')
        points.append((m["time"],0,"照片",key,m["name"]))
    events.sort(key=lambda e: stamp(e["stamp"]).timestamp() if stamp(e["stamp"]) else math.inf)
    motion = Counter()
    event_html = []
    for e in events:
        t = stamp(e["stamp"])
        target = e["target"] if e["target"] in ids else files_by_pip[e["pip"]]
        if e["kind"] in ("Motor Z changed","Piezo Z changed"):
            motion[(e["pip"], e["kind"])] += 1
            continue
        title = " · ".join(str(x) for x in (e["kind"],e["text"]) if x)
        clock = t.strftime("%H:%M:%S") if t else "—"
        event_html.append(f'<li><a class="experiment-line" href="#{target}"><time class="lt">{clock}</time>'
                          f'<span class="ld"></span><span>{h(title)}</span></a></li>')
        points.append((e["stamp"],0,"事件",target,title))
    motion_text = " · ".join(f"{p} {k} × {n}" for (p,k),n in motion.items())
    journals = ('<details class="journal-links"><summary>原始日志</summary>'+h(motion_text)+''.join(f'<div>{a}</div>' for a in logs)+'</details>') if logs else ""
    filters = ''.join(f'<button data-f="{v}" class="{"on" if v=="全部" else ""}">{v}</button>' for v in ("全部","IV","EP","DT","有备注","已处理"))
    nav = [('top','实验与结论'),('pips','Pipette 总览')]
    if issues: nav.append(('check','待核实'))
    nav += [('hl','重点数据'),('tl','记录与时间线'),*((p["id"],p["label"]) for p in pips),('proc','处理与分析'),('photos','全部照片')]
    nav = ''.join(f'<a href="#{h(k)}">{h(v)}</a>' for k,v in nav)
    warn = '<section id="check" class="warn"><h2>待核实</h2><ul>'+''.join(f'<li>{h(i)}</li>' for i in issues)+'</ul></section>' if issues else ""
    facts = []
    for label, group, fields in [('电解液','electrolyte',('concentration','composition','ph')),('脂质','lipid',('type','concentration','solvent')),
                                 ('肽','peptide',('type','concentration','unit')),('放大器','amplifier',('model','alpha','beta'))]:
        obj=md.get(group) or {}
        values = [("pH " if k=="ph" else k+" " if k in ("alpha","beta") else "")+str(obj[k])
                  for k in fields if obj.get(k) not in (None,"") and not (k=="unit" and not obj.get("concentration"))]
        facts.append(f'<div><div class="lbl">{label}</div>{h(" · ".join(values)) or "—"}</div>')
    tags = {f["sim"] for f in files if f["sim"] is not None}
    mode = "模拟采集" if tags=={True} else "含模拟与实验录制" if len(tags)>1 else "实验采集" if tags else ""
    seed=json.dumps(processing,ensure_ascii=False,allow_nan=False).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    estimates = [f'<li><a href="#{f["id"]}">{h(f["filename"])}</a> · {h(f["estimate"])}</li>' for f in files if f["estimate"]]
    summary = ('<details class="protocols"><summary>I–V 电阻与 EP 击穿标记</summary><ul>'+''.join(estimates)+'</ul></details>') if estimates else ""
    draft=sha256(json.dumps([name, exp.get("date","")],ensure_ascii=False).encode()).hexdigest()
    details = (f'<details class="protocols"><summary>协议与 PSD</summary>{protocols}{psd}</details>' if protocols or psd else '')
    data = Path(__file__).parent
    css=(data/"report.css").read_text(encoding="utf-8")
    js=(data/"review.js").read_text(encoding="utf-8")
    date=h(exp.get("date",""))
    marker=f'<span class="sub">{h(mode)}</span>' if mode else ""
    return f'''<!doctype html><html lang="zh-CN" data-lda-report="{VERSION}" data-draft-key="{draft}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{h(name)} · LDA 实验报告</title><style>{css}</style></head><body>
<header><div class="bar"><b>LDA 实验报告 {VERSION}</b><span class="sub">{h(name)}</span>{marker}<span id="draft-status" role="status"></span></div></header>
<div class="wrap"><nav aria-label="本页">{nav}</nav><main><section class="pad" id="top"><h1>{h(name)}</h1><span class="sub">{date}　{h(exp.get("operator",""))}</span>
<a id="npa-launch" class="npa-launch" hidden>打开 NPA3 处理数据 ↗</a>
<div class="concl"><label for="experiment-conclusion">本次结论</label><textarea id="experiment-conclusion" rows="2" data-draft="conclusion"></textarea></div>
<div class="grid4">{"".join(facts)}</div><p class="meta">{len(pips)} 个 Pipette · {len(files)} 个 TDMS · {len(media)} 份媒体 · <span id="npa-count">0</span> 次处理保存</p>
{("<p>"+h(exp["notes"])+"</p>") if exp.get("notes") else ""}</section>
<section id="pips"><h2>Pipette 总览</h2><div class="overview-scroll"><table class="review-table"><thead><tr><th>Pipette</th><th>Cell / Lipid Membrane</th><th>文件数 / IV · EP · DT</th><th>初筛标记</th><th>简述</th></tr></thead>
<tbody>{"".join(review)}</tbody></table></div>{summary}</section>{warn}
<section class="pad" id="hl"><h2>重点数据</h2><div class="cards">{"".join(top) or '<span class="sub">暂无已备注或已处理的录制。</span>'}</div></section>
<section id="tl"><h2>记录与时间线</h2><div class="filters">{filters}</div>{"".join(groups)}{details}</section>
<section id="proc" class="pad"><div class="proc-heading"><div><h2>处理与分析</h2><div class="proc-sub"><span id="result-summary"></span> <span id="npa-status"></span></div></div>
<div class="proc-tools"><button id="show-processing-log">处理事件</button><button id="npa-sync">刷新记录</button></div></div><div id="npa-results"></div></section>
<div id="inline-events"></div><section id="photos" class="pad"><h2>全部照片与录像</h2><div class="photos">{"".join(photos) or '<span class="sub">暂无登记的媒体。</span>'}</div></section></main>
<aside class="rail"><div class="rhead"><b>采集时间线</b></div>{draw_timeline(points)}<div id="rail-events"><div id="event-console"><div class="event-tabs" role="group" aria-label="事件日志">
<button id="experiment-tab" aria-pressed="true">实验事件 <span>{len(events)}</span></button><button id="processing-tab" aria-pressed="false">处理事件 <span id="proc-event-count"></span></button></div>
<div id="experiment-panel" class="event-panel"><ol class="log">{"".join(event_html)}</ol>{journals}</div><div id="processing-panel" class="event-panel" hidden><ol class="log" id="processing-log"></ol></div></div></div></aside></div>
<span id="processing-records-url" hidden data-src="{h(projection)}"></span><script type="application/json" id="trace-seed">{seed}</script><script>{js}</script></body></html>'''
