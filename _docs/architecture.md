# NECRO – Architecture: who talks to whom

Two use cases cover almost every setup. Both end in the same place: a turn runs in
NECRO, and the turn may reach out to a sibling or to a swarm model.

Three conditions decide which path exists:

- `peer` is only registered when `remote` is on (`REMOTE` in `necro.py`).
- The `swarm` list in `necro.cfg` is read only while `remote` is on
  (`swarm.resolve`). `NECRO_SWARM` in the environment works without it.
- A peer turn carries the chain: `hops` goes up, `PEER_MAX_HOPS` stops it.

## 1. Local session -> peer and/or swarm

```mermaid
flowchart TD
    A["NECRO A<br/>App + Agent<br/>main session"] -->|"model emits a tool call"| T{"which tool"}
    T -->|peer| P["tool: peer<br/>only when remote=on"]
    T -->|"delegate / consult"| S["tool: delegate<br/>tool: consult"]
    P -->|"discovery: /tmp/necro/*.json"| Q["sibling NECRO B<br/>PeerAPI"]
    Q -->|"POST /api/prompt"| R["B: peer queue<br/>busy = queue, no 409"]
    R --> U["B: own turn<br/>own model, own UI,<br/>own context, own tools"]
    U -->|"final reply"| A
    S -->|"cfg swarm list<br/>read only when remote=on"| M["agent server<br/>Ornith / Qwen / ..."]
    M -->|delegate| D["own tool loop<br/>bash, read_file<br/>in A's container"]
    M -->|consult| C["Q and A, no tools<br/>max 3 follow-ups"]
```

The three routes differ in what they reach, not only in how:

| Tool | Reaches | Sees A's context | Runs tools |
|---|---|---|---|
| `peer` | a second NECRO with its own UI and session | no | yes, its own |
| `delegate` | a model on another server | no | yes, in A's container |
| `consult` | a model on another server | no, it sees only A's answers | no |

## 2. Telegram -> NECRO -> peer and/or swarm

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
    TURN --> SW["delegate / consult<br/>to a swarm model"]
    PEER --> REPLY["final reply"]
    SW --> REPLY
    REPLY --> SEND["tg.send chat_id<br/>typing indicator,<br/>milestone every 20 steps"]
```

## The shared part

Everything below `turn` in the second diagram is the first diagram. The origin of a
prompt (keyboard or Telegram) changes only who starts the turn and where the reply
goes. Tool registration, peer discovery and the swarm path are the same code.
