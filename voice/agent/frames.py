from dataclasses import dataclass

from pipecat.frames.frames import SystemFrame


@dataclass
class OwnerSpeechFrame(SystemFrame):
    """The owner started speaking (sent by HindiTurnTaker so the brain can stop its silence timer)."""


@dataclass
class QuietSpeechFrame(SystemFrame):
    """Speech much quieter than the owner's own voice was ignored (someone near him): the brain may ask him to repeat."""
