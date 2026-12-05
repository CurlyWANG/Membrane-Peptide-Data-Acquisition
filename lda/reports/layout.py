"""HTML presentation shared by previews and reports opened from the Data page."""
from html import escape

STYLE = """
:root{color-scheme:light;--ink:#152f37;--muted:#52676b;--line:#cedbd8;--paper:#fff;--green:#00675e}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;background:#f4f7f5;color:var(--ink);
font:15px/1.55 "PingFang SC","Microsoft YaHei",system-ui,sans-serif}
main{max-width:1100px;margin:auto;padding:32px 26px 64px}.mast{display:flex;justify-content:space-between;color:var(--muted);
font-size:12px;border-bottom:2px solid var(--green);padding-bottom:12px}
header{padding:26px 0 16px}h1{font-size:clamp(32px,5vw,54px);line-height:1.15;margin:4px 0 12px;overflow-wrap:anywhere}
h2{font-size:23px;margin:0 0 16px}h3{font-size:17px}h4{font-size:14px;margin:0;overflow-wrap:anywhere}
p{margin:8px 0}.context,small,figcaption,.empty{color:var(--muted)}.tag{display:inline-block;color:#155f56;
border:1px solid #9ebeb4;border-radius:3px;padding:1px 7px;font-size:12px;margin-right:8px}
.stats{display:grid;grid-template-columns:repeat(4,1fr);border-block:1px solid var(--line);margin-top:20px}
.stat{padding:12px 8px}.stat b{display:block;font-size:26px;line-height:1.3;font-variant-numeric:tabular-nums}
nav{display:flex;gap:10px 20px;flex-wrap:wrap;padding:10px 0 18px}nav a{font-size:14px}
a{color:var(--green);text-decoration-thickness:1px;text-underline-offset:3px}a:hover{color:#003d37}
section{background:var(--paper);padding:22px 24px;margin:12px 0;border:1px solid var(--line);border-radius:6px}
summary{font-weight:600;cursor:pointer;padding:6px 0}details{margin:5px 0}.scroll{overflow:auto}
table{border-collapse:collapse;width:100%;font-size:13px}th{text-align:left;color:var(--muted);background:#eff5f2}
td,th{padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}
td:first-child{font-variant-numeric:tabular-nums}p,li,small{overflow-wrap:anywhere}.missing{color:#975216}
.records{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:12px;margin:8px 0}
.record{padding:11px 14px;border:1px solid var(--line);border-radius:4px}.record small{font-size:11px}
figure{margin:8px 0 0}figure svg{width:100%;height:46px;color:#156f6e;background:#f4f8f5}
figcaption{font-size:11px}ul{padding-left:1.3em}footer{color:var(--muted);font-size:12px;margin-top:24px}
.photo{display:block;max-width:165px;max-height:105px;margin:4px 0}.record .context{font-size:12px}
@media(max-width:560px){main{padding:16px 10px}section{padding:16px 12px}.stat{padding:8px 2px}.stat b{font-size:21px}}
@media print{body{background:white}main{padding:0}nav{display:none}.record,tr{break-inside:avoid}section{border:0;padding:8px 0}}
"""


def conditions(md):
    peptide = md.get("peptide") or {}
    electrolyte = md.get("electrolyte") or {}
    lipid = md.get("lipid") or {}
    conditions = []
    for label, values in [
        ("电解液", [electrolyte.get("concentration"), electrolyte.get("composition")]),
        ("脂质", [lipid.get("type"), lipid.get("concentration")]),
        ("肽", [peptide.get("type"), peptide.get("concentration"),
               peptide.get("unit") if peptide.get("concentration") not in (None, "") else ""]),
    ]:
        value = " ".join(str(v) for v in values if v not in (None, ""))
        if value:
            conditions.append(f"{label}　{value}")
    return conditions


def render_page(name, md, flags, counts, sections, generated):
    exp = md.get("experiment", {})
    latest = conditions(md)
    note = exp.get("notes")
    status = {frozenset({True}): "模拟采集", frozenset({False}): "实验采集",
              frozenset({True, False}): "含模拟与实验录制"}.get(frozenset(flags), "")
    tag = f'<span class="tag">{status}</span>' if status else ""
    context = " · ".join(escape(str(v)) for v in (exp.get("date"), exp.get("operator")) if v)
    stats = "".join(f'<div class="stat"><b>{counts[k]}</b>{label}</div>'
                    for k, label in [("pipettes", "Pipette"), ("files", "TDMS 录制"),
                                     ("events", "操作事件"), ("media", "照片与录像")])
    nav = "".join(f'<a href="#s{i}">{title}</a>' for i, (title, _, _) in enumerate(sections))
    body = []
    for i, (title, content, empty) in enumerate(sections):
        content = content or f'<p class="empty">{empty}</p>'
        body.append(f'<section id="s{i}"><h2>{title}</h2>{content}</section>')
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(name)} · LDA 实验报告</title>
<style>{STYLE}</style></head><body><main><div class="mast"><strong>LDA / 单次实验报告</strong>
<span>{generated:%Y-%m-%d %H:%M} 生成</span></div><header><h1>{escape(name)}</h1>
<p class="context">{tag}{context}</p>{'<p>最近保存的条件　'+'　 /　 '.join(map(escape, latest))+'</p>' if latest else ''}
{'<p><strong>实验备注</strong>　'+escape(str(note))+'</p>' if note else ''}<div class="stats">{stats}</div>
</header><nav aria-label="报告目录">{nav}</nav>{''.join(body)}
<footer>LDA · 单次实验报告　|　{escape(name)}</footer></main></body></html>"""
