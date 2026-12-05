"""The deterministic helper scripts in scripts/ must work standalone and
return machine-parseable JSON (that is the point: no LLM text parsing)."""
import json
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def run(*args):
    p = subprocess.run([sys.executable, str(SCRIPTS / args[0]), *args[1:]],
                       capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout.strip()


def test_sys_check_all_json():
    rc, out = run("sys_check.py", "all")
    assert rc == 0
    d = json.loads(out)
    assert "disk" in d and "section" in d["disk"]


def test_sys_check_disk_rows():
    rc, out = run("sys_check.py", "disk", "/")
    assert rc == 0
    d = json.loads(out)
    assert isinstance(d["data"], list)
    assert {"fs", "mount", "use_pct"} <= set(d["data"][0])


def test_sys_check_bad_command():
    rc, out = run("sys_check.py", "nonsense")
    assert rc == 2


def test_lint_check_needs_path():
    rc, out = run("lint_check.py", "lint_check.py")
    assert rc == 2
    assert "error" in json.loads(out)


def test_test_check_runs_pytest(tmp_path):
    t = tmp_path / "test_ok.py"
    t.write_text("def test_pass():\n    assert True\n")
    rc, out = run("lint_check.py", "test", str(t))
    assert rc == 0
    d = json.loads(out)
    assert d["ok"] is True


def test_test_check_reports_failures(tmp_path):
    t = tmp_path / "test_fail.py"
    t.write_text("def test_fail():\n    assert False\n")
    rc, out = run("lint_check.py", "test", str(t))
    assert rc == 1
    d = json.loads(out)
    assert d["ok"] is False
    assert d["findings"] and "test_fail" in d["findings"][0]["test"]


def test_code_edit_imports_sort(tmp_path):
    f = tmp_path / "m.py"
    f.write_text("import requests\nimport os\nimport sys\nfrom pathlib import Path\n")
    rc, out = run("code_edit.py", "imports-sort", str(f))
    assert rc == 0
    lines = f.read_text().splitlines()
    assert lines[0].startswith("import os")
    assert lines[-1] == "import requests"


def test_code_edit_placeholder(tmp_path):
    f = tmp_path / "cfg.txt"
    f.write_text('{"host": "{{HOST}}", "port": {{PORT}}}')
    tpl = tmp_path / "tpl.json"
    tpl.write_text(json.dumps({"HOST": "10.0.0.1", "PORT": 8080}))
    rc, out = run("code_edit.py", "placeholder", str(f), str(tpl))
    assert rc == 0
    d = json.loads(out)
    assert d["ok"] is True and d["leftover_placeholders"] == []
    assert '"host": "10.0.0.1"' in f.read_text()


def test_code_edit_placeholder_reports_leftover(tmp_path):
    f = tmp_path / "cfg.txt"
    f.write_text("a: {{HOST}}, b: {{MISSING}}")
    tpl = tmp_path / "tpl.json"
    tpl.write_text(json.dumps({"HOST": "x"}))
    rc, out = run("code_edit.py", "placeholder", str(f), str(tpl))
    assert rc == 0
    d = json.loads(out)
    assert d["leftover_placeholders"] == ["MISSING"]
