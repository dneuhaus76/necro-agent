#!/usr/bin/env python3
"""Deterministic edit helpers for coding tasks - repeatable transformations
the model should not re-implement by hand each time.

  code_edit.py imports-sort PATH          -> sort import blocks (stdlib first) in place
  code_edit.py placeholder PATH TEMPLATE  -> replace {{KEY}} placeholders from a JSON file
                                             (template: {"KEY": "value", ...})

Both operate in place and print one JSON result. Exit 0 = ok, 1 = error."""
import json
import re
import sys


def imports_sort(path):
    """Sort the top import block of a Python file: stdlib, then third-party/local.
    Only plain 'import x' / 'from x import y' lines at column 0 are touched;
    comments and blank lines inside the block are kept with their import."""
    try:
        with open(path, encoding="utf-8") as f:
            src = f.read()
    except OSError as e:
        return {"ok": False, "error": str(e)}
    lines = src.splitlines(keepends=True)
    # find the first contiguous run of import/from lines (allowing blank/comment between)
    start = None
    block = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith(("import ", "from ")) and not s.startswith("from __future__"):
            if start is None:
                start = i
            block.append((i, ln))
        elif start is not None and (s == "" or s.startswith("#")):
            continue  # keep scanning - part of the header
        elif start is not None:
            break  # first non-import line ends the block

    def _root(ln):
        m = re.match(r"from\s+([\w.]+)\s", ln) or re.match(r"import\s+([\w.]+)", ln)
        return m.group(1).split(".")[0] if m else ""

    STDLIB = set(getattr(sys, "stdlib_module_names", ())) or {
        "os", "sys", "re", "json", "time", "pathlib", "subprocess", "socket",
        "shutil", "signal", "threading", "collections", "contextlib", "functools",
        "itertools", "math", "typing", "urllib", "http", "sqlite3", "hashlib",
    }

    def key(item):
        _, ln = item
        root = _root(ln)
        return (0 if root in STDLIB else 1, root.lower(), ln)

    # sort the extracted lines as a group, then write them back onto the
    # original positions (keeps file length and surrounding code untouched)
    ordered = [ln for _, ln in sorted(block, key=key)]
    for (i, _), new_ln in zip([b for b in block], ordered):
        lines[i] = new_ln
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(lines))
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "file": path, "imports_sorted": len(block)}


def placeholder(path, template_path):
    """Replace {{KEY}} placeholders in PATH with values from a JSON template file."""
    try:
        with open(path, encoding="utf-8") as f:
            src = f.read()
        with open(template_path, encoding="utf-8") as f:
            tpl = json.loads(f.read())
    except (OSError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    if not isinstance(tpl, dict):
        return {"ok": False, "error": "template must be a JSON object"}
    count = 0
    for k, v in tpl.items():
        occurrences = src.count("{{" + k + "}}")
        if occurrences:
            count += occurrences  # real occurrence count (a value may appear several times)
            src = src.replace("{{" + k + "}}", str(v))
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(src)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    leftover = re.findall(r"\{\{(\w+)\}\}", src)
    return {"ok": True, "file": path, "replaced_keys": count,
            "leftover_placeholders": sorted(set(leftover))}


def main(argv):
    if len(argv) < 3:
        print(json.dumps({"error": "usage: code_edit.py imports-sort|placeholder PATH [TEMPLATE]"}))
        return 2
    cmd = argv[1]
    if cmd == "imports-sort":
        result = imports_sort(argv[2])
    elif cmd == "placeholder":
        if len(argv) < 4:
            print(json.dumps({"error": "placeholder needs PATH and TEMPLATE.json"}))
            return 2
        result = placeholder(argv[2], argv[3])
    else:
        print(json.dumps({"error": f"unknown command {cmd}"}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
