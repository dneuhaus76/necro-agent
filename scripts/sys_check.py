#!/usr/bin/env python3
"""Deterministic system-administration checks with JSON output.

Instead of the model parsing raw `ps`/`netstat`/`df` text (error-prone, token-
heavy), this script returns structured facts:

  sys_check.py services [name ...]   -> systemd unit states (systemctl)
  sys_check.py disk [path]           -> filesystem usage (df)
  sys_check.py ports [port ...]      -> listening TCP sockets (ss / netstat fallback)
  sys_check.py proc [pattern]        -> matching processes (ps)
  sys_check.py all                   -> all of the above in one JSON object

Exit code: 0 = checks ran (even if a check reports problems), 2 = bad usage.
No dependencies beyond the Python stdlib; degrades gracefully when a tool is
missing (reports {"error": ...} for that section instead of crashing)."""
import json
import re
import shutil
import subprocess
import sys


def _run(cmd, timeout=10):
    """Run a command, return (stdout+stderr text, returncode). Never raises."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (p.stdout + p.stderr).strip(), p.returncode
    except FileNotFoundError:
        return None, 127  # tool missing
    except subprocess.TimeoutExpired:
        return "", -1


def _missing(section, name):
    return {"section": section, "error": f"{name} not available"}


def services(*names):
    """systemd unit states. Without names: list failed + running units."""
    if not shutil.which("systemctl"):
        return _missing("services", "systemctl")
    out = {}
    if names:
        for n in names:
            txt, rc = _run(["systemctl", "is-active", n])
            out[n] = {"active": (txt or "").strip(), "rc": rc}
    else:
        txt, _ = _run(["systemctl", "list-units", "--type=service",
                       "--state=running,failed", "--no-pager", "--plain", "--no-legend"])
        units = []
        for line in (txt or "").splitlines():
            parts = line.split()
            if len(parts) >= 4:
                units.append({"unit": parts[0], "load": parts[1],
                              "state": parts[2], "sub": parts[3]})
        out["units"] = units
    return {"section": "services", "data": out}


def disk(path="/"):
    """Filesystem usage for path (or all mounts)."""
    if not shutil.which("df"):
        return _missing("disk", "df")
    txt, rc = _run(["df", "-h", "-P", path or "/"])
    if rc != 0:
        return {"section": "disk", "error": (txt or f"df failed (rc {rc})")}
    rows = []
    for line in (txt or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 6:
            rows.append({"fs": parts[0], "size": parts[1], "used": parts[2],
                         "avail": parts[3], "use_pct": parts[4], "mount": parts[5]})
    return {"section": "disk", "data": rows}


def ports(*wanted):
    """Listening TCP sockets. With port numbers: only those (0 = all)."""
    tool = "ss" if shutil.which("ss") else ("netstat" if shutil.which("netstat") else None)
    if not tool:
        return _missing("ports", "ss/netstat")
    cmd = ["ss", "-ltnp"] if tool == "ss" else ["netstat", "-ltnp"]
    txt, rc = _run(cmd)
    if rc != 0 and txt is None:
        return _missing("ports", tool)
    rows = []
    for line in (txt or "").splitlines():
        m = re.search(r"(?:0\.0\.0\.0|\*|::|\[::\]|[\d.]+):(\d+)\b", line)
        if not m:
            continue
        port = int(m.group(1))
        if wanted and port not in wanted:
            continue
        rows.append({"port": port, "line": line.strip()})
    return {"section": "ports", "data": rows}


def proc(pattern):
    """Processes matching a pattern (ps + grep-free filtering in Python)."""
    txt, rc = _run(["ps", "-eo", "pid,ppid,user,%cpu,%mem,etime,args"])
    if rc != 0:
        return {"section": "proc", "error": txt or f"ps failed (rc {rc})"}
    try:  # an invalid pattern must not crash the script with a traceback
        rx = re.compile(pattern, re.IGNORECASE) if pattern else None
    except re.error as e:
        return {"section": "proc", "error": f"invalid regex pattern: {e}"}
    rows = []
    for line in (txt or "").splitlines()[1:]:
        if rx and not rx.search(line):
            continue
        parts = line.split(None, 5)
        if len(parts) >= 6:
            rows.append({"pid": parts[0], "ppid": parts[1], "user": parts[2],
                         "cpu": parts[3], "mem": parts[4], "etime": parts[5].split()[0] if parts[5].split() else "",
                         "args": parts[5]})
    return {"section": "proc", "data": rows[:100]}


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "all"
    args = argv[2:]
    if cmd == "services":
        result = services(*args)
    elif cmd == "disk":
        result = disk(args[0] if args else "/")
    elif cmd == "ports":
        try:
            wanted = [int(a) for a in args]
        except ValueError:
            print(json.dumps({"error": "ports expects port numbers"}))
            return 2
        result = ports(*wanted)
    elif cmd == "proc":
        result = proc(args[0] if args else "")
    elif cmd == "all":
        result = {"services": services(), "disk": disk(), "ports": ports()}
    else:
        print(__doc__.strip().splitlines()[1])
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
