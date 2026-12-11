"""Telegram command vocabulary (no App state, no config: pure data + one parser).
Split out of necro.py (M-1): the composition root keeps only the dispatch, this
module owns the command list, the /help text and the typo check."""

def tg_command(text):
    """Split a Telegram message into (command, argument). A command starts with '/';
    the client appends '@botname' in groups ('/model@necro_bot x'), which is not part
    of the command. A plain prompt returns ('', text)."""
    if not text.startswith("/"):
        return "", text
    head, _, rest = text.partition(" ")
    return head.split("@", 1)[0].lower(), rest.strip()


# the commands a Telegram user can send (shown by /help). Anything else is a prompt.
# SSOT: the /help text is derived from this list, and the same list is pushed to
# Telegram (setMyCommands) so the client shows them in its own command menu.
# Descriptions: complete words, short enough for the narrow column in the
# Telegram client menu. The API allows 256 chars, but a long text is cut by the
# CLIENT - and a cut word looks like a typo ("interrupt the current tur").
# test_tg_commands.py holds the ceiling and rejects a mid-word cut.
TG_COMMAND_SPECS = (
    ("stop", "abort the running turn"),
    ("new", "new session, reset context"),
    ("model", "show details / switch model"),
    ("status", "context and token usage"),
    ("tg_sendfile", "send a local file to telegram"),
    ("compact", "shrink the context now"),
    ("branch", "go back to an earlier point"),
    ("tg_menu_update", "push the command menu"),
    ("help", "this list"),
    ("tg_menu_remove", "clear the Telegram command menu"),
    ("quit", "quit NECRO"),
)
# every command the Telegram side answers itself - anything else starting with '/'
# is a typo (a prompt would cost a turn and confuse the user with an agent reply)
TG_KNOWN = frozenset({"/" + name for name, _ in TG_COMMAND_SPECS} | {"/commands"})
TG_COMMANDS = (
    "Commands from Telegram:\n"
    + "".join(f"  /{name:<14} - {desc}\n" for name, desc in TG_COMMAND_SPECS)
    + "  <Text>         - normal prompt (starts a turn)"
)
# read-only queries: answered immediately, even while a turn runs - they only read
# state (tokens, help text), so queueing them behind a tool call would just be stale.
TG_INSTANT_CMDS = ("/help", "/status")
