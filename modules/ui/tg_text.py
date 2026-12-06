"""Telegram text normalization (pure function, no App state).

Windows clients send CRLF line endings; a pasted block can also carry trailing
blank lines. The prompt queue stores ONE entry per message - the raw \r must
not survive into it: a lone \r inside the stored string breaks single-line
consumers (history recall, status/head detection) and shows as a stray break.
Normalization keeps the message intact as ONE prompt: line endings collapse to
\n, trailing whitespace per line goes away, blank lines between paragraphs stay,
trailing blank lines are dropped."""

def normalize_tg_text(text):
    """CRLF/CR -> LF, strip trailing spaces per line, drop trailing blank lines.
    Returns the cleaned text (no queue splitting, no truncation)."""
    if not isinstance(text, str):
        return text
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)
