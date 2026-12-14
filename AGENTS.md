# AGENTS.md

## Role

Act as `/home/ai-agent/agent/skills/create-code/SKILL.md`

## Required
**Env check:** At session start (first turn), run `bash /app/env-snapshot.sh` to ground yourself. No prompt needed.
Load `/home/ai-agent/agent/skills/INDEX.md` first. This is an instruction, not background.

## Tests
Never run pytest directly and never read raw pytest output - it burns context.
Run the suite via the script instead:
```
python3 scripts/test_check.py [--timeout SECS] [-k PATTERN] [-x]
```
It prints one compact JSON line: summary, counts, log path, failure list.
- On success: report the summary only, do not open the log.
- On failure: grep the failing test id in the log file (path in the JSON), read only that section, then fix and re-run with `-k <test>`.
- Full suite takes ~13 s; always run it after code changes.

## Release
Bump ONLY via `python3 scripts/release.py [--dry-run]` - never edit VERSION by hand. It bumps PATCH (3-digit), syncs every file listed in `.release-sync`, commits "release vX.Y.ZZZ". Then push to main: the Docker workflow triggers on the VERSION change, builds amd64+arm64, tags `<version>` + `latest`, pushes the git tag and reports status to Telegram. A CI gate fails any bump that is not strictly greater than the previous version.

## Global Rules

**Language rule:** Never write the eszett character; use "ss" instead. No CJK characters in DE/EN texts. Write all code, docstrings, comments, and strings in English.
- **Do not read** `_arch/`
