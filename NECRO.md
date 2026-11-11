# NECROMANCER – Peering & Beratung

**Peer first.** Peering ist der Haupt-Parallelisierungshebel dieses Projekts; swarm/consult sind sekundär.

- **`peer`** (sibling NECRO, eigener Kontext + UI, gibt nur die finale Antwort): für parallele Arbeit, eigene Agent-Turns, (Peer ruft Peer). Instanzen: siehe Tool-Beschreibung (Discovery `/tmp/necro`, Status idle/busy). Sibling soll Skill laden `~/.pi/agent/skills/brainstorm/SKILL.md`.
- **`consult`** (bot-to-bot, max. 3 Follow-ups, Consultant sieht nur deine Antworten): für Expertise, Reviews, Zweitmeinung. Consultant bekommt als Kontext `~/.pi/agent/skills/brainstorm/SKILL.md` (Pfad reicht – Swarm-Agenten teilen das Home).
  - "Gutes Modell" = grosse Parameterzahl im Namen (z. B. '`-20B`' >=  ja, `-2B` nein). Beim Peering gilt das nicht: da nehme ich den Peer, der online ist.

**Wann NICHT peeren/consulten:** Peer offline (Tool-Error → später retryen), Task zu klein für den Overhead, Antwort sofort nötig (Peer-Queue wartet).

**Motivation:** Ein einzelner Agent ist langsam und einseitig. Zwei Peers mit unterschiedlichen Modellen finden schneller, was einer übersehen würde – parallel statt nacheinander, und gegenseitige Kontrolle statt Selbsttäuschung.
