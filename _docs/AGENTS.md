# _docs – Documentation

Rules for this directory. Read this before you add or change a doc here.

## Purpose
`_docs/` holds deep dives on **behaviour**: why a mechanism works the way it does,
which invariant it protects, which failure it prevents. The README links to these
files. They are not loaded into the agent context by default - read one when the
task needs it.

`necro.py` and `modules/` remain the source of truth. A doc that contradicts the
code is a bug, and the doc is wrong.

## Rules
- **Do not document the test suite.** No test inventory, no per-file table, no
  test count. Such a list goes stale within a week - `testing.md` claimed 424
  tests while the suite already had 481. The tests are the specification: their
  names and docstrings say what they cover, `python3 -m pytest test/ -q` says how
  to run them. The two invariants that are not guessable live in
  `test/conftest.py` (no surviving background service, no real Telegram poll).
- **Behaviour, not code.** Do not restate a function in prose. Explain the
  constraint, the coupling, the trap.
- **Verify before you write.** Run the command, read the function, grep the
  call site. A doc written from memory is the main source of rot.
- **One file per topic**, named after the topic, like the existing files.
- **Keep it short.** If a topic needs more than a page, it is probably two topics.

## Style
- English. ASD-STE100 in spirit: one idea per sentence, active voice, short
  sentences, one term per concept.
- No ticket, review or bug IDs. Write the reason, not a pointer to a document
  the reader does not have.
- No history. Describe the present state; history belongs in the commit message.
- de_CH.UTF-8 character set. No eszett (write "ss"). No CJK characters.
