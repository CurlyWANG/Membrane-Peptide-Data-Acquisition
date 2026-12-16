"""Ratchet existing exceptions without silently allowing new ones."""
import ast
from collections import Counter
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ("legacy" + "/private", "tools" + "/npa_report")
# Counts in PRIVATE order. The curation lookup is debt pending design approval.
ALLOWED = {
    ".gitignore": (1, 1),
    "AGENTS.md": (1, 1),
    "docs/CODE_REVIEW_2026-12-08_v4.1.0-alpha.11.md": (2, 2),
    "docs/EXPERIMENT_REPORT_1.0.md": (1, 0),
    "docs/UI_DESIGN_SPEC.md": (1, 0),
    "lda/reports/curation.py": (1, 0),
}


def test_private_references():
    try:
        result = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True)
    except FileNotFoundError:
        pytest.skip("git unavailable, cannot enumerate tracked files")
    if result.returncode and not (ROOT / ".git").exists():
        pytest.skip("not a git checkout, cannot enumerate tracked files")
    result.check_returncode()
    errors = []
    for name in result.stdout.decode().split("\0"):
        path = ROOT / name
        if not name or path.is_symlink() or not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        remaining = list(ALLOWED.get(name, (0, 0)))
        for i, line in enumerate(data.decode(errors="replace").splitlines(), 1):
            for j, ref in enumerate(PRIVATE):
                count = line.count(ref)
                if count > remaining[j]:
                    errors.append(f"{name}:{i} {ref}")
                remaining[j] = max(0, remaining[j] - count)
    assert not errors, "\n".join(errors)


NIKON = "lda/hardware/cameras/direct_camera/nikon_backend.py"
SILENT = [
    ("lda/core/recording.py", "_fail"),
    (NIKON, "probe_param"),
    (NIKON, "OnNewImage"),
    (NIKON, "probe_sdk"),
    ("lda/protocols/library.py", "save"),
    ("lda/ui/dialogs/data_viewer.py", "_color"),
    ("lda/ui/panels/quick_control.py", "changed"),
    ("lda/ui/panels/quick_control.py", "changed"),
]


def test_silent_handlers():
    allowed = Counter(SILENT)
    errors = []
    for path in sorted((ROOT / "lda").rglob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_bytes(), filename=name)
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler) or len(node.body) != 1:
                continue
            if node.type and ast.unparse(node.type) not in ("Exception", "BaseException"):
                continue
            stmt = node.body[0]
            if not (isinstance(stmt, ast.Pass) or
                    isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
                    and stmt.value.value is Ellipsis):
                continue
            owner = node
            while not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                owner = parents[owner]
            function = getattr(owner, "name", "<module>")
            key = (name, function)
            if allowed[key]:
                allowed[key] -= 1
            else:
                errors.append(f"{name}:{node.lineno} {function}")
    assert not errors, "\n".join(errors)
