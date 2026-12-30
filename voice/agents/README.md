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

## The RR agent's job: the check-in call

When the terms call books a load, the server works out the trip and schedules one call to that driver (`truckmatch/trip.py`):

1. **Trip:** the road from the loading town to the unloading town (OpenStreetMap roads), its km, and hours at a truck's average speed (40 km/h, `TRUCK_AVG_KPH`).
2. **When:** 7 hours after loading (9:00 am on the pickup date). A trip under 5 hours: 12 hours after the booking.
3. **The call (`rr/brain.py`):** the RR agent says it is the RR transporter, that the booking is confirmed, and asks where he is (village or highway). Up to 3 asks.
4. **The place:** the server finds it on the map (the match nearest the route), says how many km are done and left, and sends the load provider's chat a map: the road start to end, the driver's place, and the road still to go.

It phones by itself only when the backend runs with `TRUCKMATCH_CHECKINS=on` **and** `TRUCKMATCH_AGENTS_ON=tezzmax,rr`. Otherwise check-ins are scheduled and listed (`GET /checkins`) and a due one waits. `POST /checkins/<id>/call-now` queues one at once.
