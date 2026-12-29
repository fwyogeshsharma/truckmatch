"""Call manager settings (Pipecat + Silero VAD + Smart Turn v3). Decided 16 Dec 2026.

Do not go back to Pipecat's defaults: in a freight-negotiation study on 8 kHz phone calls
(arXiv 2611.19118) the default 0.2 s silence wait cut the carrier off mid-sentence 513 times.
Why each value: docs/call-manager-research.md and docs/voice-agent-roles.md.
"""

PIPECAT_MIN_VERSION = "1.18.0"     # Plivo + 8 kHz fixes

# Plivo audio stream
PLIVO_SAMPLE_RATE = 8000           # μ-law, both directions; set the transport's output rate to this too
TURN_MODEL_SAMPLE_RATE = 16000     # Smart Turn v3 expects 16 kHz: upsample Plivo audio for it

# Silero VAD: silence before the owner counts as finished (default 0.2 s).
# Owners pause mid-number ("अड़तालीस… हज़ार"). Range 0.6–0.8 s. Hindi turn-taking test (16 Dec 2026,
# voice/lab/results/turn_score.md): 0.8 s is the only setting with no cut-offs on pauses up to 0.7 s,
# at a cost of ~0.83 s wait after the owner stops. Pauses of 1 s are still cut (the read-back catches wrong prices).
VAD_STOP_SECS = 0.8
VAD_STOP_SECS_RANGE = (0.6, 0.8)

# Turn detector: Smart Turn v3 on (default off). BSD-2, lists Hindi (its own benchmark: Hindi 90.1%).
# In our synthetic-voice test it said "finished" at 100% of mid-number pauses, so it barely helped
# (cut-offs at 0.8 s: 26% with it vs 32% without). Kept on (42 ms per check, no extra waits seen); re-test with real voices.
SMART_TURN_ENABLED = True
MAX_TURN_WAIT_SECS = 2.5           # never wait longer than this for the end of a turn
MAX_TURN_HARD_SECS = 10.0          # talk all around with no 0.8 s pause (a crowd, a TV): the turn is ended here anyway
MAX_TURN_AUDIO_SECS = 6.0          # a turn longer than this is answered at the next 0.8 s pause

# "Sounds unfinished" rule (truckmatch.hindi.sounds_unfinished): if the transcript at the end of a turn stops on
# a bare number ("अड़तालीस…"), "lakh", a joining word ("aur", "lekin") or a filler ("देखो भाई"), wait this much
# longer for the owner to continue before answering. Covers the 1 s pauses that 0.8 s alone still cuts.
UNFINISHED_EXTRA_WAIT_SECS = 0.7

# Interruption: the owner must say at least this many words to stop the agent (default: any sound),
# so "haan", "ajá" or road noise doesn't cut the agent off.
MIN_INTERRUPTION_WORDS = 2

# Booking: always read back "₹X pakka?" and book only on a clear yes.
# Implemented in truckmatch/agents.py (Coordinator._confirm, finding W2); not a Pipecat setting.
READBACK_BEFORE_BOOKING = True


# ---- Pipeline details (17 Dec 2026), used by voice/agent -------------------------------------------
# Background talk: the owner's mouth is at the phone, people around him are much quieter. A turn whose voice is this
# many dB below the loudest owner turn so far is someone else (ignored, and it cannot interrupt the agent).
QUIET_BELOW_OWNER_DB = 10.0
BACKGROUND_TALK_SHARE = 0.2   # speech on the line during this share of the agent's own talking = people around him:
                              # only then are quieter voices cut out (a quiet call keeps every word of a soft owner)
BACKGROUND_TALK_MIN_SECS = 3.0  # judged after this much of the agent's talking
OWNER_GUESS_SECS = 5.0         # before his first reply: the loud end of the last 5 s of speech is taken as his level
OWNER_LEVEL_TURNS = 5          # the owner's level: the middle (median) of his last this many replies, so one loud
                               # bystander turn cannot move it
QUIET_RELEARN_AFTER = 3        # this many quiet turns in a row and none taken: he moved the phone, learn his level again
QUIET_ASK_REPEAT_MAX = 2       # after an ignored quiet voice, ask the owner to repeat at most this often a call ...
QUIET_ASK_REPEAT_GAP_SECS = 15.0   # ... and not again within this many seconds (chatter all around: just ignore it)
MIN_SPEECH_DBFS = -50.0        # quieter than this is never the owner (a far voice or line noise)
NOISY_FLOOR_DBFS = -38.0       # background this loud while the owner is silent: the call is marked noisy
VAD_CONFIDENCE = 0.7            # Silero: speech if probability >= this (Pipecat default)
VAD_START_SECS = 0.2            # speech must last this long to start a turn (Pipecat default)
# The ears only give words after the turn, so "2 words" is measured as speech length while the agent talks:
# about 0.8 s of the owner's voice is 2 Hindi words. A short "haan" / "hmm" over the agent is ignored.
MIN_INTERRUPTION_SECS = 0.8
SILENCE_REPROMPT_SECS = 7.0     # owner silent this long after the agent spoke: "हैलो, क्या आप सुन पा रहे हैं?"
SILENCE_REPROMPTS = 1           # after this many, say goodbye and end the call
LLM_WAIT_SECS = 3.0             # reply the rules don't understand: wait this long for the local model, then fall back
MAX_CALL_SECS = 300             # hard stop for one call
EARS_URL = "http://127.0.0.1:8701"
MOUTH_URL = "http://127.0.0.1:8702"
AGENT_VOICE = "male"            # indic-tiny: female | male;  Parler: female = Divya, male = Rohit
                                # (the Hindi lines follow it: "बोल रहा हूँ" / "बोल रही हूँ")
CALL_LOG_DIR = "logs/calls"     # one JSON per call (no database; decided 17 Dec 2026)
