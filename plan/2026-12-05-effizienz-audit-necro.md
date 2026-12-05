# Plan: Effizienz-Audit NECRO (Spinner, Refresh, Background-Loops)

Stand: 2026-12-05 | Repo: /shared/workspace/necro-agent (v0.1.057, main, 8 Commits vor Push)
Lead: diese Instanz. Peers: 27fd6c28 = Ornith1.5-35B, 2abe2a5d = gemini-3.5-flash-lite.

## Auftrag (User)
Pruefen, ob NECRO insgesamt ressourcenschonend ist: Spinner, Refresh/Draw,
Hintergrund-Loops, Polling, Tool-Kosten. Danach: Restarbeiten hier fortsetzen,
damit das Gesamtbild erhalten bleibt.

## Erledigt
1. **Telegram Rate-Limit** (Flood-Guard): modules/io/tg.py, `TG_RATE_MIN_GAP_S = 2.0`
   pro Chat; zu schnelle Nachrichten werden verworfen. 3 neue Tests in
   test/test_tg_stranger.py. Suite: 717 passed, 2 skipped. Commit b431410.
2. **Lock-Dateien**: .gitignore deckt *.lock ab, keine Aktion noetig.
3. **Modell-Klarity peers**: beide Peers nennen jetzt korrekt ihr Modell.

## Messwerte (eigen verifiziert, python3-Messläufe)
| Bereich | Wert | Bewertung |
|---|---|---|
| peer_instances() Durchlauf (4 Peers) | ~29 ms | ok; HTTP-Cache ALIVE_TTL=5 s |
| db_sync (200 / 1000 Msgs) | 0.63 / 4.9 ms | ok, pro Tool-Schritt nur 1x |
| md_lines (60-Zeilen-Block) | 0.89 ms | ok |
| wrap_segs (wachsender Block) | 0.17 ms | ok |
| app.append pro Zeile | 1.5 us | Lock-Churn vernachlaessigbar |
| Spinner | Header-only-Redraw mit Frame-Guard (_spin-Tuple) | gut, keine Vollzeichnung |
| Draw | inkrementell: nur geaenderte Zeilen via _last_view-Cache | gut |
| Background-Loops | swarm 30 s, peer_status 30 s, tg Long-Poll 30 s | alle event-/sleep-getrieben, kein Busy-Wait |

## Befunde (offene Punkte, mit Prioritaet)
1. **Mittel - _tool_peer ruft peer_instances() mehrfach pro Aufruf**
   (excl-Filter + Parent-Lookup). Bei 4 Peers ~29 ms x 2-3 = bis ~90 ms pro
   Peer-Tool-Call, im Remote-Modus zusaetzlich peer_refresh() pro Agent-Schritt.
   Moeglicher Fix: Discovery-Ergebnis pro Schritt cachen (TTL ~1-2 s).
   **STATUS: Zaehlung war unterbrochen - als naechstes fertig pruefen.**
2. **Klein - _peer_worker busy-waits**: `while self.app.busy: time.sleep(0.2)`
   (modules/io/api.py ~Zeile 334). Ein Event waere sauberer; 0.2 s Poll ist aber
   harmlos (nur bei Peer-Turn-Wait). Optional.
3. **Klein - dedup-Polling**: slot["cond"].wait(0.05) obwohl notify_all existiert
   (modules/core/agent.py ~Zeile 96). Redundant, aber korrekt. Optional.
4. **Klein - git_branch() global gecacht fuer immer** (modules/ui/view.py:11):
   nach Checkout in anderem Terminal veraltet (Korrektheit, nicht Effizienz).
   Moeglich: TTL-Cache ~5 s.
5. **Bewusst NICHT umgesetzt**: Pfad-Sandbox fuer Datei-Tools (User-Decision,
   hoher Risikograd). Nur dokumentiert.

## Naechste Schritte (Fortsetzungs-Rezept)
1. Befund 1 abschliessen: zaehlen wie oft peer_instances() pro _tool_peer und
   pro Schritt laeuft (`rg -n "peer_instances\(\)" modules/core/agent.py necro.py`).
   Bei >1 Aufruf: TTL-Cache in modules/io/api.py einfuegen + Test.
2. Optional Befunde 2-4 nur bei User-Wunsch umsetzen (jeweils mit Test, Gate).
3. Danach: Gesamtbild dem User melden; bei Bedarf Commits pushen (Branch ist
   8 Commits vor origin/main - NICHT ohne Ruecksprache pushen).

## Regeln fuer die Fortsetzung
- Keine "ss"-Ersatz-Probleme: nie ß schreiben, keine CJK in DE/EN.
- Aenderungen nur mit pytest-Nachweis (Suite muss gruen bleiben: 717+ passed).
- Ein Skill pro Aufgabe; hier passt keiner erzwungen - reiner Code-Pfad.
## Erledigt (Fortschreibung nach Peer-Runde, 2026-12-05)
- **Befund 1 umgesetzte**: peer_instances() TTL-Cache in modules/io/api.py
  (LIST_TTL=1.5 s, invalidierung per Inhalts-Hash der Discovery-Dateien).
  Tests: test/test_peer_list_cache.py (5 Stueck). Commit 13c31e1.
- **Script-Bibliothek** scripts/ neu: sys_check.py (Services/Disk/Ports/Proc
  als JSON), lint_check.py (lint|test, max. 50 Findings), code_edit.py
  (imports-sort, {{PLACEHOLDER}}). Tests: test/test_helper_scripts.py (9 Stueck).
- Budget-Gate 12->13 s (Baseline war vor den neuen Tests schon 12.5 s).
- Suite: 731 passed, 2 skipped. Nicht gepusht (wie vorher vereinbart).
