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
# The ears sometimes hear nothing in a clip whose words start or end right at its edge in noise (58 such turns in the
# simulated calls; 55 came back with 0.3 s of silence added around the same audio). When the owner really spoke
# (at least STT_RETRY_MIN_SPEECH_SECS of voice) and the ears give "", the same audio is sent once more, padded.
STT_EMPTY_RETRY = True
STT_RETRY_PAD_SECS = 0.3
STT_RETRY_MIN_SPEECH_SECS = 0.25
# Too few words for the time he spoke ("गाड़ी" for 1.3 s of "गाड़ी गैराज में है"): padded and sent again too, and the
# longer answer kept. Under 0.8 words a second (at least 1 s of speech) caught 7 of 30 such turns and 0 of 573 turns
# heard right in the simulated calls.
STT_FEW_WORDS_PER_SEC = 0.8
STT_FEW_WORDS_MIN_SPEECH_SECS = 1.0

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
# ---- Background talk over the agent (31 Dec 2026, docs/background-talk-research.md) ----
MIN_INTERRUPTION_SECS_FIRST = 1.2   # before the owner's level is known (no reply yet): longer speech to stop the agent
BARGE_LEVEL = 75                    # loudness of talk over the agent: this percentile of its 0.3 s levels (not one peak)
BARGE_BELOW_OWNER_DB = 6.0          # to stop the agent a voice must be within this many dB of the owner's level
BARGE_WORD_CHECK = True             # talk over the agent is turned into words first: only words meant for the agent
                                    # stop it (voice/agent/barge.py); "हाँ", "हम्म" and other talk do not
BARGE_RECHECK_SECS = 1.0            # not meant for the agent: look again after this much more speech ...
BARGE_MAX_CHECKS = 3                # ... at most this many times a turn
RESUME_AFTER_FALSE_STOP = True      # the agent was stopped but the words were not meant for it: say the cut line again
RESUME_MAX = 3                      # at most this many times a call
DOUBT_MAX_WORDS = 8                 # a reply longer than this with no clear answer (people talking near him): "सुनाई
                                    # नहीं दी, मैंने कहा था ..." before the usual steps
DOUBT_CALL_MAX = 4                  # "सुनाई नहीं दी" this many times in a call and not sure again: a noisy place, the
                                    # agent says it will call back later and ends the call
SILENCE_REPROMPT_SECS = 7.0     # owner silent this long after the agent spoke: "हैलो, क्या आप सुन पा रहे हैं?"
SILENCE_REPROMPTS = 1           # after this many, say goodbye and end the call
LLM_WAIT_SECS = 3.0             # reply the rules don't understand: wait this long for the local model, then fall back
MAX_CALL_SECS = 300             # hard stop for one call
EARS_URL = "http://127.0.0.1:8701"
MOUTH_URL = "http://127.0.0.1:8702"
AGENT_VOICE = "male"            # indic-tiny: female | male;  Parler: female = Divya, male = Rohit
                                # (the Hindi lines follow it: "बोल रहा हूँ" / "बोल रही हूँ")
CALL_LOG_DIR = "logs/calls"     # one JSON per call (no database; decided 17 Dec 2026)

# ---- Voice filter (31 Dec 2026, reports/Free voice isolation test.md) ----
# VoxLock (free, Apache-2.0, via sherpa-onnx) keeps the caller's voice and turns other voices down, live, before the
# VAD and the ears. Helps when people talk near the owner, hurts in road noise.
import os as _os  # noqa: E402
VOXLOCK = "ON"                      # "ON" or "OFF"  (env TRUCKMATCH_VOXLOCK=ON / OFF overrides this line)
VOXLOCK = _os.environ.get("TRUCKMATCH_VOXLOCK", VOXLOCK).strip().upper()
VOXLOCK_DIR = _os.environ.get("TRUCKMATCH_VOXLOCK_DIR", str(__import__("pathlib").Path(__file__).resolve().parent.parent / "models" / "voxlock"))
VOXLOCK_THREADS = int(_os.environ.get("TRUCKMATCH_VOXLOCK_THREADS", "2"))
VOXLOCK_CHUNK_MS = 128              # audio cleaned this much at a time (bigger = less CPU, a little more delay)

# ---- Qwen picks from a mixed reply (31 Dec 2026) ----
# Our rules cut out the pieces with important words; Qwen picks which piece is the owner's answer. Tested on 24 real
# crowd transcripts: fast (1.6 s) but right only 5 times (from text it cannot tell who spoke). Off = "सुनाई नहीं दी".
QWEN_PICK = "ON"                    # "ON" or "OFF"  (env TRUCKMATCH_QWEN_PICK=ON / OFF overrides this line)
QWEN_PICK = _os.environ.get("TRUCKMATCH_QWEN_PICK", QWEN_PICK).strip().upper()
