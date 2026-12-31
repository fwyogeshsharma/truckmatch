"""His reply came through as no words. The ears get the same audio once more with silence around it (the words were at
the clip's edge); if still nothing, the agent says "आपकी बात सुनाई नहीं दी। मैंने कहा था: ..." and its last line again."""
import asyncio

from tests.test_call_model import _call
from tests.test_second_call import LOAD
from voice import call_settings as cfg
from voice.agent.turn import HindiTurnTaker
from voice.agents.tezzmax.script import VOICE as V

SORRY = V["unheard"]


# ------------------------------------------------------------------ the ears: padded and sent again
class FakeEars:
    def __init__(self, answers):
        self.answers, self.sent = list(answers), []

    async def hear(self, pcm, sr):
        self.sent.append(pcm)
        return self.answers.pop(0), 0.1


class FakeTurnModel:
    def _predict_endpoint(self, a):
        return {"probability": 0.9}


def _check(answers, speech_secs=1.5):
    t = HindiTurnTaker.__new__(HindiTurnTaker)          # no models loaded: only the check is tested
    t.sr, t.ears, t.turn_model = 16000, FakeEars(answers), FakeTurnModel()
    t.speech_total, t.check_gen, t.in_turn, t.result = speech_secs, 1, True, None
    t.silence_run, t.forced = 0.0, False                 # still in the pause: the result is kept, the turn not ended
    audio = b"\x01\x00" * 16000
    asyncio.run(t._run_check(audio, 1))
    return t, audio


def test_no_words_from_real_speech_is_sent_again_padded():
    t, audio = _check(["", "नहीं गाड़ी खाली नहीं है"])
    pad = b"\0\0" * int(cfg.STT_RETRY_PAD_SECS * 16000)
    assert t.ears.sent == [audio, pad + audio + pad]


def test_heard_words_and_tiny_noises_are_not_sent_again():
    t, _ = _check(["हाँ ठीक है"])
    assert len(t.ears.sent) == 1
    t, _ = _check([""], speech_secs=0.1)                # a click, not speech
    assert len(t.ears.sent) == 1


def test_too_few_words_for_the_time_spoken_is_sent_again_and_the_longer_kept():
    t, _ = _check(["गाड़ी", "गाड़ी गैराज में है"], speech_secs=1.5)
    assert len(t.ears.sent) == 2 and t.result[1] == "गाड़ी गैराज में है"
    t, _ = _check(["गाड़ी", ""], speech_secs=1.5)                 # the retry heard less: the first answer stays
    assert t.result[1] == "गाड़ी"
    t, _ = _check(["हाँ ठीक है"], speech_secs=1.5)                # 2 words a second: normal, not sent again
    assert len(t.ears.sent) == 1


# ------------------------------------------------------------------ the agent: "not heard", then its last line again
def test_first_call_unheard_says_so_and_repeats_the_offer():
    b, _, said = _call([""])
    assert said[-1].startswith(SORRY) and "रुपये" in said[-1] and not b.ending


def test_two_unheard_then_the_usual_steps_and_a_real_reply_resets():
    b, _, said = _call(["", ""])
    assert said[-1].startswith(SORRY) and said[-2].startswith(SORRY)
    b, _, said = _call(["", "", ""])
    assert not said[-1].startswith(SORRY)                # third time: the old narrower-question steps
    b, _, said = _call(["", "कहाँ से कहाँ जाना है", ""])
    assert said[-1].startswith(SORRY) and b.unheard == 1


def test_not_free_questions_unheard_repeats_the_question_word_for_word():
    b, _, said = _call(["अभी गाड़ी लगी हुई है", ""])
    assert said[-1] == f"{SORRY} {V['free_q_route']}"
    b, _, said = _call(["अभी गाड़ी लगी हुई है", "", "आगरा से सूरत जा रही है", "परसों", "नहीं"])
    assert b.ending and b.outcome()["free"]["free_city"] == "surat"


def test_second_call_unheard_repeats_the_last_line():
    from voice.agent.brain import TruckMatchBrain
    from voice.agent.trace import CallTrace
    from truckmatch.calls import build_deal
    co, tid = build_deal(LOAD, "+919811111111", stage="book")
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))
    said = []

    async def say(text, why=""):
        if not why.startswith(("unheard", "quiet voice", "silence")):
            b.last_line = text
        said.append(text)

    async def hang(reason):
        b.ending = True
    b._say, b._hang_up = say, hang
    for line in b._drain_mine():
        b.last_line = line

    async def run():
        await b._on_owner("हाँ सुनाइए")
        await b._on_owner("")
    asyncio.run(run())
    assert said[-1] == f"{SORRY} {said[-2]}" and not b.ending
