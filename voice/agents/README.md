# Call agents: TezzMax and RR

Two agents phone truck owners. They use the same LLM (Qwen via Ollama), the same pricing rules and the same PostgreSQL
database. What differs is **what each one says and how its call goes**, kept in separate files:

| File | TezzMax (`tezzmax/`) | RR (`rr/`) |
|---|---|---|
| `script.py` | every spoken line (`VOICE`) | only the lines that differ (`OVERRIDES`); the rest are TezzMax's |
| `deal.py` | sets up a call: the opening offer, the second call's terms | the TezzMax set-up, said in the RR lines |
| `brain.py` | `TezzMaxBrain`: runs the call | `RRBrain(TezzMaxBrain)`: the same until a method is written here |

**Shared, not copied:** `truckmatch/` (LLM, pricing, companies, database) and `voice/agent/` (ears, mouth, turn-taking,
call tracker, dialler).

**Which agent calls:** the request's `agent`, else the `TRUCKMATCH_AGENT` setting (on the server), else `tezzmax`.
**Only TezzMax is switched on for now.** An agent that is off is never used: TezzMax makes the call. To let RR call,
set `TRUCKMATCH_AGENTS_ON=tezzmax,rr` on the server.
The database keeps it in `calls.agent`, so a call can be traced to the agent that made it.

**Change what RR says:** add or edit a line in `rr/script.py`. **Change how an RR call goes:** override the method in
`rr/brain.py` (for example `_truck_question`, `_part_line`, `_second_owner`).

**Add a third agent:** copy `rr/` to a new folder and add a line to `AGENTS` in `__init__.py`.
