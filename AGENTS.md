# AGENTS.md

## Role
Act as `/home/ai-agent/agent/skills/create-code/SKILL.md`.

## Required
- First turn: run `bash /app/env-snapshot.sh` to ground yourself. No prompt needed.
- Load `/home/ai-agent/agent/skills/INDEX.md` first. It is an instruction, not background.

## Tests
Never run pytest directly and never read raw pytest output - it burns context. Run the suite via this script instead:
```
python3 scripts/test_check.py [--timeout SECS] [-k PATTERN] [-x]
```
The script prints one compact JSON line with summary, counts, log path, failure list.
- Success: report only the summary. Do not open the log.
- Failure: grep the failing test id in the log file (path is in the JSON). Read that section only. Fix it and re-run with `-k <test>`.
- Full suite takes ~13 s. Run it after every code change.

## Release
Bump versions ONLY via `python3 scripts/release.py [--dry-run]`. Never edit VERSION by hand. The script bumps PATCH (3 digits), syncs all files in `.release-sync`, and commits "release vX.Y.ZZZ". Then push to main: the Docker workflow builds amd64+arm64, tags `<version>` + `latest`, pushes the git tag, and reports status via Telegram. A CI gate fails any bump that is not greater than the previous version.

## Global Rules
- Language rule: never write the eszett character - use "ss". No CJK characters in DE/EN texts. Write all code, docstrings, comments, and strings in English.
- Do not read `_arch/`.
- peers do never read './test/'.
