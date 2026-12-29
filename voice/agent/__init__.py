"""TruckMatch voice agent: Pipecat pipeline that phones truck owners in Hindi.

    owner audio -> HindiTurnTaker (Silero VAD + Smart Turn v3 + "sounds unfinished" + ears) -> the agent's brain (voice/agents/<agent>/brain.py)
                (Coordinator) -> Mouth (TTS service) -> transport output
"""

# The agent's Hindi lines must match the voice's gender (रहा / रही): set once, for every way a call is run.
from truckmatch.llm import set_agent_gender as _set_gender
from voice import call_settings as _cfg

_set_gender(_cfg.AGENT_VOICE)
