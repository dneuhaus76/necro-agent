#!/usr/bin/env python3
"""Deterministic code-feedback normalization: run linters/tests and return only
the normalized, deduplicated findings instead of raw output the model must parse.

  lint_check.py [--tool auto|flake8|ruff|pylint] PATH...   -> style/lint findings (JSON)
  test_check.py  PATH...                                    -> pytest results (JSON)

Both print one JSON object: {"ok": bool, "findings": [...], "summary": "..."}.
Exit code 0 = ran fine, 1 = findings reported, 2 = usage/runner error.
Findings are capped (max 50 each) to keep the model context small."""
import json
import re
import shutil
import subprocess
import sys

MAX_FINDINGS = 50


def _run(cmd, timeout=120):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.stdout + p.stderr, p.returncode
    except FileNotFoundError:
        return None, 127
    except subprocess.TimeoutExpired:
        return "", -1


def _pick_tool():
    for t in ("ruff", "flake8"):
        if shutil.which(t):
            return t
    return "pylint" if shutil.which("pylint") else None


def lint(paths, tool=None):
    tool = tool or "auto"
    if tool == "auto":
        tool = _pick_tool()
    if not tool:
        return {"ok": False, "error": "no linter found (install ruff or flake8)",
                "findings": [], "summary": "no linter available"}
    # validate paths at the boundary: no shell involved, but a leading '-' would be
    # parsed as an option by the linter (option injection), so reject it explicitly
    bad = [str(p) for p in paths if not str(p).strip() or str(p).startswith("-")]
    if bad:
        return {"ok": False, "error": f"invalid path argument(s): {bad}",
                "findings": [], "summary": "usage error"}
    cmd = [tool] + list(paths)
    if tool == "ruff":
        cmd += ["--output-format", "concise"]
    elif tool == "flake8":
        cmd += ["--format", "%(path)s:%(row)s:%(col)s: %(code)s %(text)s"]
    txt, rc = _run(cmd)
    if txt is None:
        return {"ok": False, "error": f"{tool} not available", "findings": [],
                "summary": f"{tool} missing"}
    findings = []
    seen = set()
    for line in txt.splitlines():
        m = re.match(r"^(?P<file>[^\s:]+):(?P<line>\d+):(?P<col>\d+):\s*(?P<rest>.*)$", line)
        if not m:
            continue
        key = (m["file"], m["line"], m["rest"][:80])
        if key in seen:
            continue
        seen.add(key)
        findings.append({"file": m["file"], "line": int(m["line"]),
                         "col": int(m["col"]), "message": m["rest"].strip()})
        if len(findings) >= MAX_FINDINGS:
            break
    ok = rc == 0
    return {"ok": ok, "tool": tool, "findings": findings,
            "summary": f"{tool}: {'clean' if ok else str(len(findings)) + ' finding(s)'}"}


def tests(paths):
    cmd = ["python3", "-m", "pytest", "-q", "--no-header", "--tb=no"] + list(paths)
    txt, rc = _run(cmd, timeout=600)
    if txt is None:
        return {"ok": False, "error": "python3 -m pytest not available",
                "findings": [], "summary": "pytest missing"}
    failures = []
    for line in txt.splitlines():
        m = re.match(r"^(?:FAILED|ERROR)\s+(\S+)", line.strip())
        if m:
            failures.append({"test": m.group(1)})
            if len(failures) >= MAX_FINDINGS:
                break
    tail = [ln for ln in txt.splitlines() if re.search(r"\d+ (passed|failed)", ln)]
    return {"ok": rc == 0, "runner_rc": rc, "findings": failures,
            "summary": tail[-1].strip() if tail else f"pytest rc {rc}"}


def main(argv):
    # single entry point: scripts/lint_check.py <lint|test> PATH...
    cmd = argv[1] if len(argv) > 1 else ""
    args = argv[2:]
    if not args:
        print(json.dumps({"error": "usage: lint_check.py <lint|test> PATH..."}))
        return 2
    if cmd == "lint":
        result = lint(args)
    elif cmd == "test":
        result = tests(args)
    else:
        print(json.dumps({"error": f"unknown mode {cmd!r} (use: lint_check.py lint|test PATH...)"}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
