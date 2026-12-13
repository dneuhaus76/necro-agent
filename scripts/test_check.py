#!/usr/bin/env python3
"""Run the pytest suite as one script and report ONLY failures.

Purpose: keep the agent context small. A full run produces thousands of
lines; the model must never read them raw. This script runs pytest in a
subprocess, writes the full output to a log file, and prints a compact
summary. Exit codes: 0 = all passed, 1 = failures found, 2 = runner error.

  test_check.py [-k PATTERN] [-x] [--timeout SECS]

Prints one JSON object:
  {"ok": bool, "passed": int, "failed": int, "errors": int,
   "duration_s": float, "log": "<path>", "failures": ["test::name - reason", ...]}

On failure, read the log file lines listed in "failures" only
(grep the test id in the log) instead of reading the whole log.
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "log"
MAX_FAILURES = 40


def parse_summary(text):
    """Extract the pytest short summary line and failure ids."""
    lines = [l for l in text.strip().splitlines() if l.strip()] if text.strip() else []
    last = lines[-1] if lines else ""
    m = re.search(r"=+\s*(.*?)\s*=+\s*$", last) or re.search(r"(^\d+ .*in [\d.]+s$)", last)
    summary_line = m.group(1) if m else last
    counts = {"passed": 0, "failed": 0, "errors": 0}
    for key in counts:
        mm = re.search(rf"(\d+) {key}", summary_line)
        if mm:
            counts[key] = int(mm.group(1))
    # Failure ids: lines like "FAILED test/test_x.py::test_name - reason"
    failures = re.findall(r"^(?:FAILED|ERROR)\s+(\S+)(?:\s+-\s+(.*))?$", text, re.MULTILINE)
    out = []
    for nodeid, reason in failures[:MAX_FAILURES]:
        out.append(f"{nodeid} - {reason.strip()}" if reason else nodeid)
    return summary_line, counts, out


def main():
    args = sys.argv[1:]
    timeout = 600
    pytest_args = ["-q", "--tb=line", "-rf", "--color=no"]
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-k":
            i += 1
            pytest_args += ["-k", args[i]]
        elif a == "-x":
            pytest_args.append("-x")
        elif a == "--timeout":
            i += 1
            timeout = float(args[i])
        else:
            pytest_args.append(a)
        i += 1

    t0 = time.time()
    try:
        p = subprocess.run(
            [sys.executable, "-m", "pytest", *pytest_args],
            cwd=ROOT, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        print(json.dumps({"ok": False, "error": f"timeout after {timeout}s",
                          "partial": (e.stdout or "")[-500:]}, ensure_ascii=False))
        return 2

    text = p.stdout + p.stderr
    LOG_DIR.mkdir(exist_ok=True)
    log_path = LOG_DIR / f"pytest_{time.strftime('%Y%m%d_%H%M%S')}.log"
    log_path.write_text(text, encoding="utf-8")
    # retention: keep the newest 50 logs so long-running setups cannot fill the disk
    old_logs = sorted(LOG_DIR.glob("pytest_*.log"), key=lambda p: p.name)[:-50]
    for _p in old_logs:
        try:
            _p.unlink()
        except OSError:
            pass  # best effort: a locked file must not fail the run

    summary_line, counts, failures = parse_summary(text)
    ok = p.returncode == 0 and counts["failed"] == 0 and counts["errors"] == 0
    result = {
        "ok": ok,
        "summary": summary_line,
        **counts,
        "duration_s": round(time.time() - t0, 1),
        "log": str(log_path),
        "failures": failures,
    }
    if not ok and not failures:
        result["tail"] = text[-800:]  # runner crashed without pytest summary
    print(json.dumps(result, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
