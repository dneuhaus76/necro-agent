# NECRO – Architecture: who talks to whom

Two use cases cover almost every setup. Both end in the same place: a turn runs in
NECRO, and the turn may reach out to a sibling instance.

Two conditions decide which path exists:

- `peer` is only registered when `remote` is on (`REMOTE` in `necro.py`).
- A peer turn carries the chain: `hops` goes up, `PEER_MAX_HOPS` stops it.

## 1. Local session -> peer

```mermaid
flowchart TD
    A["NECRO A<br/>App + Agent<br/>main session"] -->|"model emits a tool call"| T{"which tool"}
    T -->|peer| P["tool: peer<br/>only when remote=on"]
    P -->|"discovery: /tmp/necro/*.json"| Q["sibling NECRO B<br/>PeerAPI"]
    Q -->|"POST /api/prompt"| R["B: peer queue<br/>busy = queue, no 409"]
    R --> U["B: own turn<br/>own model, own UI,<br/>own context, own tools"]
    U -->|"final reply"| A
```

## 2. Telegram -> NECRO -> peer

```mermaid
flowchart TD
    U["Telegram app"] --> API["Bot API<br/>cloud"]
    API -->|"long poll getUpdates<br/>backoff 6..60 s"| LOOP["tg.py _loop"]
    LOOP --> ROUTE{"_route<br/>chat_id whitelisted?"}
    ROUTE -->|no| STR["stranger queue<br/>alert, no turn"]
    ROUTE -->|yes| SUB["necro.py tg_submit"]
    SUB -->|"/stop /status /new /model /help"| NOW["answered at once"]
    SUB -->|"any other text"| TURN["turn in NECRO<br/>same path as a typed prompt"]
    TURN --> PEER["peer to sibling NECRO B"]
    PEER --> REPLY["final reply"]
    REPLY --> SEND["tg.send chat_id<br/>typing indicator,<br/>milestone every 20 steps"]
```

## The shared part

Everything below `turn` in the second diagram is the first diagram. The origin of a
prompt (keyboard or Telegram) changes only who starts the turn and where the reply
goes. Tool registration and peer discovery are the same code.
