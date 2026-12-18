# TruckMatch voice agent (Pipecat pipeline)

The phone-call engine. The same code runs tests and live calls; only the audio ends and the voice change.

```
owner audio ─► HindiTurnTaker ─► TruckMatchBrain ─► MouthProcessor ─► audio out
               turn.py            brain.py           speech.py
               Silero VAD         Coordinator        mouth service
               Smart Turn v3      (rules + limits)   (indic-tiny now,
               ears service       call log (JSON)     Parler on server)
               "sounds unfinished"
```

| File | Job |
|---|---|
| `turn.py` | When has the owner finished? Silero VAD (0.8 s silence) → Smart Turn v3 + ears in parallel → wait 0.8 s, 1.5 s ("sounds unfinished") or 2.5 s (Smart Turn unsure and words unclear). A clear yes/no/price never waits 2.5 s. Interruption after ~2 words (0.8 s) of speech; a short "haan" over the agent is ignored. If the owner is still talking when the agent starts, the agent stops. |
| `brain.py` | Owner's words → `Coordinator.carrier_reply` → spoken reply. Opening offer, "हैलो, क्या आप सुन पा रहे हैं?" after 7 s of silence, hang-up when booked/closed/silent, 5 min limit. One JSON log per call in `logs/calls/<date>/` (no database). |
| `speech.py` | Reply text → mouth service, sentence by sentence (first sentence ready in ~0.3 s). |
| `clients.py` | HTTP clients for the ears (`:8701`) and mouth (`:8702`) services. |
| `trace.py` | **Call tracker**: per turn, what the owner said (script + audio), what the ears heard (match ✅/❌), turn-taking, what the rules / LLM understood, ML price band and acceptance chance, which Coordinator rule fired and why, state before → after, what the agent said (text + audio + time to make). Output `logs/calls/<date>/<call_id>/trace.md`, `trace.json`, `audio/`, `call.wav` |
| `sim.py` | Simulated owner and phone line for tests without a mic; stereo recording (left owner, right agent). |
| `bot.py` | Runs one demo call (Pune → Chennai, 12 t). |
| `../services/` | `ears_server.py` (IndicConformer, tm-nemo image), `mouth_server.py` (indic-tiny or Parler). |
| `../call_settings.py` | Every tested setting. |

Spoken lines are Devanagari templates `T["voice"]` in `truckmatch/llm.py`; prices, numbers, cities and dates
are spoken as words (`truckmatch.hindi.spoken_facts`). The Coordinator uses them for any owner in
`co.voice_phones`.

## Call tracker output (every call, test or live)

```
logs/calls/2026-12-17/20261217-04bc46/
   trace.md      readable report: one section per owner turn
   trace.json    everything, for scripts
   audio/owner_01.wav … agent_05.wav      each turn's audio
   call.wav      whole call, stereo: left owner, right agent (simulations)
```
The decision notes come from `Coordinator.trace` (`truckmatch/agents.py`): they are only recorded, never used to decide.

## Run it (Windows, from D:\truckmatch)

```bash
bash voice/start_services.sh                       # ears + mouth in Docker (about 1 min to load)
.venv/Scripts/python -m voice.agent.bot sim        # simulated call, no mic; prints the call log path
.venv/Scripts/python -m voice.agent.bot sim --phone --noise 0.01          # 8 kHz like Plivo, with noise
.venv/Scripts/python -m voice.agent.bot sim --script "!रुको रुको, सत्तर हज़ार लगेगा|हाँ|हाँ पक्का"  # interrupt
.venv/Scripts/python -m voice.agent.bot sim --script "-"                 # owner never answers

.venv/Scripts/python -m voice.agent.bot devices    # list mics and speakers
.venv/Scripts/python -m voice.agent.bot local --mic 2 --speaker 5        # talk to it yourself (headphones!)
bash voice/start_services.sh stop                  # stop ears + mouth
```

`.venv` is TruckMatch's own Python 3.11 environment (Pipecat 1.18); it does not touch other projects.
In `local` mode use headphones: through laptop speakers the agent hears itself and stops talking.
If there are no headphones, add `--no-barge-in` (the owner then cannot interrupt).

## Tested 17 Dec 2026 (simulated owner, indic-tiny voices, laptop CPU)

| Test | Result |
|---|---|
| "नहीं" → rate → "सत्तर… हज़ार लगेगा" (1 s pause) → "ठीक है" → "हाँ पक्का" | ✅ booked ₹67,100, hung up, log + recording |
| Same at 8 kHz with noise (`--phone --noise 0.01`) | ✅ same |
| Owner interrupts the opening | ✅ agent stops, answers the new price |
| Owner silent | ✅ "हैलो…" once, then goodbye and hang-up |
| Answer delay after the owner stops | 1.3–2.1 s on this laptop (0.8 s silence rule + ~0.5 s ears check + ~0.3 s first sentence) |

Found and fixed while testing: a clear "हाँ पक्का" waited 2.5 s because Smart Turn was unsure (now the words
decide); the owner's continuation was ignored when it overlapped the agent's start (now the agent stops);
long lines took 2.3 s before any sound (now sentence by sentence).

## Not done yet

- **YET TO APPLY:** cache fixed sentences, 2 copies of ears and mouth, multi-call test (see `docs/voice-agent-roles.md`).

- **Plivo connector** (FastAPI WebSocket + Pipecat's `PlivoFrameSerializer`, 8 kHz μ-law) and the answer URL.
- Parler on a GPU server (`MOUTH_ENGINE=parler`, needs HF token); real-voice tests; WhatsApp receipt after booking.
