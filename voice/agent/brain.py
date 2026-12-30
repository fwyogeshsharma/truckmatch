"""The TezzMax agent's brain now lives in voice/agents/tezzmax/brain.py (the RR agent's in voice/agents/rr/brain.py).
This name stays so older imports keep working."""
import time  # noqa: F401  (tests patch voice.agent.brain.time)

from voice.agents.tezzmax.brain import *  # noqa: F401,F403
from voice.agents.tezzmax.brain import TezzMaxBrain

TruckMatchBrain = TezzMaxBrain
