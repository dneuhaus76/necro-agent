"""Telegram text normalization: CRLF from Windows clients must not break the queue."""
from modules.ui.tg_text import normalize_tg_text


def test_normalize_all_cases():
    # pure function: one test covers every normalization rule
    assert normalize_tg_text("zeile eins\r\nzeile zwei\r\n") == "zeile eins\nzeile zwei"
    assert normalize_tg_text("a\rb\r\nc") == "a\nb\nc"          # bare CR
    assert normalize_tg_text("kopf\r\n\r\ninhalt\r\n   \r\n\r\n") == "kopf\n\ninhalt"  # inner blank kept, trailing dropped
    assert normalize_tg_text("x  \n") == "x"                    # trailing spaces per line
    assert normalize_tg_text(None) is None


def test_route_crlf_stays_one_prompt():
    from modules.io.tg import TelegramBot
    b = TelegramBot("tok", whitelist=("111",))
    b._loop = lambda: None  # no polling thread in tests
    b._route({"update_id": 1, "message": {
        "text": "zeile eins\r\nzeile zwei", "chat": {"id": 111}}})
    assert b.q == [("zeile eins\nzeile zwei", 111, "")]  # one message = one entry, no \r left


def test_route_pure_crlf_not_queued():
    from modules.io.tg import TelegramBot
    b = TelegramBot("tok", whitelist=("111",))
    b._loop = lambda: None
    b._route({"update_id": 2, "message": {"text": "\r\n\r\n", "chat": {"id": 111}}})
    assert b.q == []  # empty after normalization -> nothing to queue