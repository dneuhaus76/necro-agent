"""tg_command() parser: splits a Telegram message into (command, argument).
Covers: plain text, command with/without @botname, empty arg, case-insensitivity."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.ui.telegram_dispatch import tg_command  # noqa: E402


def test_plain_text_is_not_a_command():
    assert tg_command("hello world") == ("", "hello world")


def test_command_with_argument():
    assert tg_command("/status now") == ("/status", "now")


def test_command_without_argument():
    assert tg_command("/stop") == ("/stop", "")


def test_botname_is_stripped():
    """In groups the client appends '@botname' – it is not part of the command."""
    assert tg_command("/model@necro_bot gemini") == ("/model", "gemini")


def test_botname_without_argument():
    assert tg_command("/stop@necro_bot") == ("/stop", "")


def test_command_is_lowercased():
    assert tg_command("/STATUS") == ("/status", "")


def test_empty_string():
    assert tg_command("") == ("", "")


def test_slash_only():
    assert tg_command("/") == ("/", "")


def test_multiple_spaces_in_argument():
    assert tg_command("/model  gemini  flash") == ("/model", "gemini  flash")
