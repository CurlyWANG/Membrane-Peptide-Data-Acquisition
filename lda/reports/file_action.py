"""Local file selection for an exported report. Also bundled with the optional Mac connector."""
import json
import os
import re
from pathlib import Path, PureWindowsPath, PurePosixPath
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit
from urllib.request import url2pathname


def report_json(report):
    """Read inert JSON payloads from LDA HTML without running report scripts."""
    html = report.read_text(encoding="utf-8")
    header = html[:1024]
    values = {"formal": 'data-lda-report="1.0"' in header,
              "trial": bool(re.search(r'data-lda-report="tube-[0-9]+"', header))}
    for tag, body in re.findall(r"<script\b([^>]*)>(.*?)</script\s*>", html, re.I | re.S):
        key = re.search(r'\bid="(report-root|report-location|inherited-trace|photo-index|curation-seed|trace-seed)"', tag)
        if key and 'type="application/json"' in tag:
            values[key[1]] = json.loads(body)
    return values


def experiment_at(root, identity):
    if not root.is_absolute() or not root.is_dir():
        return False
    if root.name != identity.get("folder"):
        return False
    manifest = root / "experiment.json"
    if manifest.is_file():
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
        return metadata.get("experiment", {}).get("id") == identity.get("name")
    sample = Path(identity.get("recording") or "")
    return (not sample.is_absolute() and ".." not in sample.parts and
            sample.suffix.lower() == ".tdms" and (root / sample).is_file())


def sibling_pipettes(root):
    """Recognize explicitly owned pipette folders in a flat LDA naming layout."""
    manifest = root / "experiment.json"
    if not manifest.is_file():
        return []
    md = json.loads(manifest.read_text(encoding="utf-8"))
    owner = md.get("experiment", {}).get("id")
    if md.get("pipette_layout") != "siblings" or not owner:
        return []
    folders = []
    for file in sorted(root.parent.glob("*/pipette.json")):
        try:
            if json.loads(file.read_text(encoding="utf-8")).get("experiment_id") == owner:
                folders.append(file.parent.resolve())
        except (OSError, ValueError, AttributeError):
            continue
    return folders


def report_action(uri):
    url = urlsplit(uri)
    if url.scheme != "lda-report-v1" or url.netloc not in ("open", "reveal"):
        raise ValueError("无效的报告链接")
    args = parse_qs(url.query, strict_parsing=True)
    location = urlsplit(args["report"][0])
    if location.scheme != "file" or location.query or location.fragment:
        raise ValueError("需要本地实验报告")
    if location.netloc not in ("", "localhost"):
        if os.name != "nt":
            raise ValueError("需要已挂载的本地实验目录")
        address = "//" + location.netloc + location.path
    else:
        address = location.path
    report = Path(url2pathname(address))
    if not report.is_absolute() or report.suffix.lower() != ".html":
        raise ValueError("需要本地 HTML 实验报告")
    payload = report_json(report)
    if not payload["formal"]:
        raise ValueError("无法识别实验报告版本")
    identity = payload.get("report-location")
    root = report.parent.parent.resolve()
    if identity:
        if report.parent.name != "Reports" or not experiment_at(root, identity):
            candidates = (identity.get("export_root"), payload.get("report-root"))
            original = next((Path(p) for p in candidates if p and experiment_at(Path(p), identity)), None)
            if original is None:
                raise ValueError("未找到此报告的实验数据，请挂载原数据卷或从实验目录重新导出")
            root = original.resolve()
    elif report.name != "experiment.html" or report.parent.name != "Reports":
        raise ValueError("请从实验目录中的报告打开")
    if url.netloc == "open":
        return "open", root
    event_id, role = args["event"][0], args["role"][0]
    for filename in ("results.json", "processing-events.json", None):
        if filename:
            journal = root / "Reports" / "Processing" / filename
            if not journal.is_file():
                continue
            entries = json.loads(journal.read_text(encoding="utf-8"))
        else:
            entries = payload.get("inherited-trace", [])
        for rec in entries:
            if rec.get("id") != event_id:
                continue
            if role == "origin":
                raw, relative = "", rec.get("origin")
            elif role == "input":
                raw, relative = rec.get("source"), rec.get("source_rel")
            elif role == "output":
                i = int(args.get("index", ["0"])[0])
                if i < 0 or i >= len(rec["outputs"]):
                    raise ValueError("输出编号无效")
                raw = rec["outputs"][i]
                rels = rec.get("outputs_rel") or []
                relative = rels[i] if i < len(rels) else None
            else:
                raise ValueError("文件类型无效")
            if not filename and not relative and raw:
                # Historical saves may use the path syntax of the other platform.
                path_type = PureWindowsPath if PureWindowsPath(raw).drive else PurePosixPath
                stored = path_type(raw)
                if not stored.is_absolute():
                    relative = stored.as_posix()
                else:
                    for base in (payload.get("report-root"), (identity or {}).get("export_root")):
                        if base and stored.is_relative_to(path_type(base)):
                            relative = stored.relative_to(path_type(base)).as_posix()
                            break
                    if relative is None:
                        raise ValueError("历史输出在实验目录之外，请从原始处理日志定位")
            if relative:
                path = (root / relative).resolve()
                if not path.is_relative_to(root) and not any(path.is_relative_to(p) for p in sibling_pipettes(root)):
                    raise ValueError("相对路径不在该实验内")
            elif raw and Path(raw).is_absolute():
                path = Path(raw)
            else:
                raise ValueError("本机无法解析登记的文件路径")
            if not path.exists():
                raise FileNotFoundError(f"文件已移动或数据卷未连接：{path}")
            return "reveal", path
    raise ValueError("未找到这条处理记录")


def register_windows_handler():
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\lda-report-v1") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:LDA experiment report")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        python = Path(sys.executable).with_name("pythonw.exe")
        runner = python if python.is_file() else Path(sys.executable)
        with winreg.CreateKey(key, r"shell\open\command") as command:
            winreg.SetValueEx(command, "", 0, winreg.REG_SZ, f'"{runner}" "{Path(__file__).resolve()}" "%1"')


if __name__ == "__main__":
    try:
        action, target = report_action(sys.argv[1])
        if action != "reveal":
            raise ValueError("请在 Mac 上启动 NPA3")
        explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
        subprocess.Popen(f'"{explorer}" /select,"{target}"', executable=str(explorer))
    except (OSError, ValueError, IndexError, KeyError, TypeError) as error:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(error), "LDA · 实验报告", 0x30)
