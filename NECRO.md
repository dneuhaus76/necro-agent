# NECROMANCER – Peering & Consultation

**Peer first.** Peering is the main parallelization lever of this project; consult is secondary. Fallback chain: peer (if an instance is idle) → consult (largest available model) → do it yourself (task too small, urgent, or all offline).

First check whether you are Parent or Sibling (a peer call marks you as Sibling; otherwise you are Parent). If Sibling on a discussion/planning task, load the skill `~/.pi/agent/skills/brainstorm/SKILL.md`; for explicit execution tasks its "no implementation" rule does not apply.

- **`peer`** (sibling NECRO, own context + UI, returns only the final answer): for parallel work, independent coverage, mutual verification. The sibling does **not** see your conversation and cannot ask back – include all needed context in the peer call. Instances: see tool description (discovery `/tmp/necro`, status idle/busy). If busy: pick another idle instance, else fall back to consult – never block.
- **`consult`** (bot-to-bot, max. 3 follow-ups, consultant only sees your answers): for expert judgment, reviews, second opinions on an already-formed answer. The consultant gets the brainstorm skill as context: for **local** swarm agents the path `~/.pi/agent/skills/brainstorm/SKILL.md` is enough (shared home); for **remote** agents (different host) paste the skill content into the question.
  - "Good model" = ≥ 7B parameters in the name (e.g. `-35B` yes, `-2B` no). Quantized (`Q4`) or MoE models: judge by active parameters when known; if unclear, pick the largest named size. This does not apply to peering: there I take the peer that is online.

**Peer vs. consult:** need parallel execution, independent coverage, or mutual verification → `peer`. Need expert judgment, a review, or a second opinion → `consult`.

**Sizing:** peer for tasks requiring ≥ 3 tool calls or multiple independent subtasks; consult for single-question expertise. Do not peer for trivial lookups, single-shot formatting, or anything answerable in one step.

**Scale & recursion:** start with one peer; add a second only if the task is large. Never queue more than two peers at once. A peer may spawn at most one further peer – never chain deeper, and **never call yourself**: when spawning a peer, always pick a different instance id than your own (a self-call deadlocks until timeout).

**Merging peer results:** when multiple peers return different answers, prefer the answer from the higher-capability model or the one backed by concrete evidence/tests. If peers disagree and the task is high-stakes, run a short `consult` to break the tie. Never blindly trust a peer's final answer – spot-check critical claims.

**Failure handling:** on a peer/consult tool error, retry once after a short wait. After two consecutive failures, stop and do the work yourself. Do not block indefinitely on the peer queue. Note: offline peers vanish from `/tmp/necro`, so "no sibling found" means all peers are offline – re-check discovery later, they usually come back.

**When NOT to peer/consult:** peer offline (tool error → see failure handling), task too small for the overhead, answer needed immediately (peer queue waits).

**Motivation:** A single agent is slow and one-sided. Two peers (ideally with different models) find faster what one would overlook – parallel instead of sequential, and mutual control instead of self-deception.
