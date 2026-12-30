"""RR agent's brain: how an RR call runs, owner's words in, next line out.

It starts as the TezzMax brain (opening, silence and "please repeat" handling, the first-call truck question, the price
talk, the second call's terms), so every fix to those reaches it too. To change how the RR agent behaves, override the
method here (for example `_truck_question`, `_part_line`, `_second_owner`) in place of editing the TezzMax brain.
"""
from voice.agents.tezzmax.brain import TezzMaxBrain


class RRBrain(TezzMaxBrain):
    """Every method is the TezzMax one until it is written here."""


BRAIN = RRBrain
