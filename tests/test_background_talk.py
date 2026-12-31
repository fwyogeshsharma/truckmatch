"""People talking near the owner (docs/background-talk-research.md, steps 1-4):
1. not sure what he said (a yes and a no together, a long mixed reply): "सुनाई नहीं दी, मैंने कहा था ..." and the line again
2. the agent was cut off by talk not meant for it: "जी, तो सुनिए:" and the cut line again
3. talk over the agent stops it only when steady-loud (not one peak) and near the owner's level; longer before his level
   is known; his level is learnt from his "हैलो" over the opening
4. talk over the agent is turned into words first: only words meant for the agent stop it
"""
import asyncio

import numpy as np

from tests.test_call_model import FakeLLM, TruckMatchBrain, demo_deal
from truckmatch.llm import yes_and_no
from voice import call_settings as cfg
from voice.agent.barge import meant_for_agent
from voice.agent.trace import CallTrace
from voice.agent.turn import HindiTurnTaker
from voice.agents.tezzmax.script import VOICE as V

SORRY, RESUME = V["unheard"], V["resume"]

CHATTER = ["अरे भाई चाय ले आओ दो कप", "आज बहुत गर्मी है यार", "मैं अभी दस मिनट में आता हूँ",
           "ड्राइवर को फ़ोन करो कहाँ रह गया", "टायर में हवा कम है चेक करवा लो", "पैसे कल दे दूँगा भाई पक्का"]
FOR_AGENT = ["रुको रुको", "नहीं गाड़ी खाली नहीं है", "बारह हज़ार लगेगा", "हैलो", "सुनाई नहीं दे रहा", "पच्चीस टन है",
             "कौन बोल रहा है", "लोडिंग कितने बजे है", "एक मिनट", "भाड़ा कम है"]


# ------------------------------------------------------------------ the word lists
def test_listening_sounds_and_other_talk_do_not_stop_the_agent():
    for t in ["हाँ", "हम्म हाँ जी", "अच्छा ठीक है", "जी", ""] + CHATTER:
        assert not meant_for_agent(t), t


def test_words_meant_for_the_agent_stop_it():
    for t in FOR_AGENT:
        assert meant_for_agent(t), t


def test_a_yes_and_a_no_in_one_reply():
    for t in ["हाँ ठीक है भेज दो नहीं मुझे नहीं करना", "नहीं, हाँ ठीक है भेज दो", "नहीं नहीं ठीक है"]:
        assert yes_and_no(t), t
    for t in ["हाँ गाड़ी खाली नहीं है", "हाँ ठीक है", "नहीं मुझे नहीं करना", "ठीक है ना", "हाँ बोलिए",
              "नहीं भाई इतने में नहीं होगा", "हाँ पक्का"]:
        assert not yes_and_no(t), t


# ------------------------------------------------------------------ the agent (steps 1, 2)
def _call(lines, decision="unclear"):
    """lines: text, or (text, interrupted)."""
    co, tid = demo_deal("+919800000002")
    co.llm = FakeLLM(co.llm, decision, 0.0)
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))
    b.truck_ok = True
    said = []

    async def say(text, why=""):
        said.append(text)

    async def hang(reason):
        b.ending = True

    b._say, b._hang_up = say, hang
    b.opening = b._drain_mine()

    async def run():
        for x in lines:
            t, cut = x if isinstance(x, tuple) else (x, False)
            await b._on_owner(t, cut)
    asyncio.run(run())
    return b, said


def test_a_yes_and_a_no_together_is_asked_again_and_never_booked():
    b, said = _call(["हाँ ठीक है भेज दो नहीं मुझे नहीं करना"], decision="accept")
    assert said[-1].startswith(SORRY) and not b.ending and not b.outcome()["booked"]
    b, said = _call(["हाँ ठीक है भेज दो नहीं मुझे नहीं करना", "हाँ ठीक है", "हाँ पक्का"], decision="accept")
    assert b.outcome()["booked"]                         # then his own clear yes and read-back yes book it


def test_a_long_mixed_reply_is_asked_again_a_short_clear_one_is_not():
    b, said = _call(["मैं अभी आता हूँ आज बहुत गर्मी है यार ड्राइवर को फ़ोन करो कहाँ रह गया"])
    assert said[-1].startswith(SORRY) and b.unheard == 1
    b, said = _call(["नहीं भाई"])                        # a short clear no: closed politely as before
    assert b.ending and not said[-1].startswith(SORRY)


def test_cut_off_by_talk_not_meant_for_the_agent_says_the_line_again():
    b, said = _call([("अरे भाई चाय ले आओ दो कप", True)])
    assert said[-1].startswith(RESUME) and "रुपये" in said[-1] and not b.ending and b.resumes == 1


def test_cut_off_by_his_own_words_is_answered_normally():
    b, said = _call([("नहीं भाई", True)])
    assert not said[-1].startswith(RESUME) and b.ending  # his "no" is his answer
    b, said = _call([("अरे भाई चाय ले आओ दो कप", False)])
    assert not said[-1].startswith(RESUME)               # not cut off: no "जी, तो सुनिए"


def test_resume_at_most_three_times_a_call():
    b, said = _call([("आज बहुत गर्मी है यार", True)] * 5)
    assert sum(s.startswith(RESUME) for s in said) == cfg.RESUME_MAX


# ------------------------------------------------------------------ the turn taker (steps 3, 4)
class FakeEars:
    def __init__(self, text):
        self.text, self.sent = text, 0

    async def hear(self, pcm, sr):
        self.sent += 1
        return self.text, 0.1


def _taker(owner_db=None, levels=(-20.0,), speech=1.0, ears_text=""):
    t = HindiTurnTaker.__new__(HindiTurnTaker)          # no models loaded
    t.sr, t.ears = 16000, FakeEars(ears_text)
    t._reset_turn()
    t.owner_db, t.owner_levels, t.voiced, t.pickup_hello = owner_db, [], [], None
    t.turn_levels, t.turn_peak_db, t.speech_total = list(levels), max(levels), speech
    t.in_turn, t.bot_speaking, t.chunk_secs = True, True, 0.032
    t.stopped = 0

    async def stop():
        t.stopped += 1
    t.broadcast_interruption = stop
    return t


def test_before_his_level_is_known_talk_must_be_longer_to_stop_the_agent():
    assert not _taker(None, speech=1.0)._may_interrupt()
    assert _taker(None, speech=1.3)._may_interrupt()
    assert _taker(-20.0, speech=0.9)._may_interrupt()    # his level known: 0.8 s is enough


def test_one_loud_syllable_does_not_make_a_quiet_voice_loud():
    # mostly 9 dB below the owner with one chunk at his level: the steady level counts, not the peak
    assert not _taker(-20.0, levels=[-29.0] * 20 + [-20.0])._may_interrupt()
    assert _taker(-20.0, levels=[-22.0] * 20)._may_interrupt()


def test_talk_over_the_agent_stops_it_only_when_meant_for_it():
    for text, stops in (("अरे भाई चाय ले आओ दो कप", 0), ("हाँ हाँ", 0), ("रुको एक मिनट", 1), ("बारह हज़ार लगेगा", 1)):
        t = _taker(-20.0, ears_text=text)
        asyncio.run(t._barge_check(b"\0\0" * 16000, t.turn_serial))
        assert t.stopped == stops and t.interrupted == bool(stops), text


def test_a_late_word_check_from_an_older_turn_does_nothing():
    t = _taker(-20.0, ears_text="रुको")
    asyncio.run(t._barge_check(b"\0\0" * 16000, t.turn_serial - 1))
    assert t.stopped == 0
    t = _taker(-20.0, ears_text="रुको")
    t.bot_speaking = False                               # the agent finished its line meanwhile
    asyncio.run(t._barge_check(b"\0\0" * 16000, t.turn_serial))
    assert t.stopped == 0


def test_his_hello_over_the_opening_gives_his_level():
    t = _taker(None, levels=[-18.0] * 10)
    t.result, t.on_turn_stats, t.silence_run = (1, "हैलो कौन", 0.8, {}), None, 0.8
    asyncio.run(t._finish())
    assert t.owner_db == -18.0
    t = _taker(None, levels=[-18.0] * 10)                # other talk over the opening: not taken as his level
    t.result, t.on_turn_stats, t.silence_run = (1, "चाय ले आओ", 0.8, {}), None, 0.8
    asyncio.run(t._finish())
    assert t.owner_db is None


def test_talk_when_the_agent_starts_a_line_stops_it_only_when_meant_for_it():
    for text, stops in (("आज बहुत गर्मी है यार", 0), ("सत्तर हज़ार", 1)):
        t = _taker(-20.0, ears_text=text, speech=0.5)
        t.bot_speaking, t.barge_in = False, True

        async def go():
            async def push(frame, direction=None):
                pass
            t.push_frame = push
            t.create_task = asyncio.ensure_future
            await _started(t)
            await t.barge_task
        asyncio.run(go())
        assert t.stopped == stops, text


async def _started(t):
    """The BotStartedSpeakingFrame branch of process_frame, without Pipecat's processor setup."""
    from pipecat.frames.frames import BotStartedSpeakingFrame
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
    orig = FrameProcessor.process_frame

    async def nothing(self, frame, direction):
        pass
    FrameProcessor.process_frame = nothing
    try:
        await HindiTurnTaker.process_frame(t, BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
    finally:
        FrameProcessor.process_frame = orig


def test_a_line_said_again_has_no_double_ji():
    b, said = _call([("अरे भाई चाय ले आओ दो कप", True)])
    assert said[-1].startswith(RESUME) and "सुनिए: जी," not in said[-1]


def test_a_long_mixed_reply_while_his_final_yes_is_awaited_does_not_end_the_call():
    chatter = "मैं अभी दस मिनट में आता हूँ खाना खाया कि नहीं ड्राइवर को फ़ोन करो कहाँ रह गया"
    b, said = _call(["हाँ ठीक है", chatter], decision="accept")          # read-back pending, then chatter with a नहीं
    assert said[-1].startswith(SORRY) and not b.ending and not b.outcome()["booked"]


def test_too_many_doubts_in_a_call_means_call_back_later():
    chatter = "मैं अभी आता हूँ आज बहुत गर्मी है यार ड्राइवर को फ़ोन करो कहाँ रह गया"
    b, said = _call([chatter, "कहाँ से कहाँ जाना है"] * 3 + [chatter] * 2)
    assert b.ending and said[-1] == V["noisy_call_back"] and b.outcome()["call_result"] == "noisy place: call back later"
    assert sum(s.startswith(SORRY) for s in said) == cfg.DOUBT_CALL_MAX


# ------------------------------------------------------------------ the model picks a piece of a mixed reply
MIXED = "खाना खाया क्या हाँ ठीक है भेज दो ड्राइवर को फ़ोन करो कहाँ रह गया"     # his yes inside chatter with a question


def test_rules_cut_out_the_pieces_with_important_words():
    from truckmatch.mixed import pieces
    assert [p["kind"] for p in pieces(MIXED)] == ["accept"]
    assert [p["kind"] for p in pieces("मैं अभी दस मिनट में आता हूँ भाड़ा कम है बारह हजार लगेगा ड्राइवर")] == \
        ["question:rate", "counter"]
    assert pieces("आज बहुत गर्मी है मैं अभी दस मिनट में आती हूँ कल दे दूंगा भाई") == []     # only chatter


def _picked(lines, pick, decision="unclear"):
    """pick: the kind of piece the fake model picks, 0 (none) or a number. Qwen picking switched ON for the test."""
    from tests.test_call_model import FakeLLM as Base
    was, cfg.QWEN_PICK = cfg.QWEN_PICK, "ON"

    class Picks(Base):
        def pick_piece(self, text, asked, listed):
            from truckmatch.mixed import pieces
            if isinstance(pick, int):
                return pick
            kinds = [p["kind"] for p in pieces(text)]
            return kinds.index(pick) + 1 if pick in kinds else 0
    co, tid = demo_deal("+919800000002")
    co.llm = Picks(co.llm, decision, 0.0)
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))
    b.truck_ok = True
    said = []

    async def say(text, why=""):
        said.append(text)

    async def hang(reason):
        b.ending = True
    b._say, b._hang_up = say, hang
    b.opening = b._drain_mine()

    async def run():
        for t in lines:
            await b._on_owner(t)
    try:
        asyncio.run(run())
    finally:
        cfg.QWEN_PICK = was
    return b, said


def test_qwen_pick_off_says_not_heard():
    was, cfg.QWEN_PICK = cfg.QWEN_PICK, "OFF"
    try:
        b, said = _call([MIXED])                         # switch OFF: no model pick, "सुनाई नहीं दी"
    finally:
        cfg.QWEN_PICK = was
    assert said[-1].startswith(SORRY)


def test_model_picks_his_yes_from_the_chatter_and_it_leads_only_to_the_read_back():
    b, said = _picked([MIXED], "accept")
    assert not said[-1].startswith(SORRY) and "पक्का?" in said[-1] and not b.outcome()["booked"]


def test_model_none_or_a_wrong_number_says_not_heard():
    for pick in (0, 7):
        b, said = _picked([MIXED], pick)
        assert said[-1].startswith(SORRY), pick


def test_model_question_is_answered_with_our_own_line():
    text = "आज बहुत गर्मी है यार माल कहाँ से कहाँ जाना है ड्राइवर को फ़ोन करो कहाँ रह गया"
    b, said = _picked([text], "question:route")
    assert not said[-1].startswith(SORRY) and not b.ending


def test_model_no_from_chatter_asks_yes_or_no_and_never_ends_the_call():
    text = "मैं अभी दस मिनट में आता हूँ नहीं भाई ड्राइवर को फ़ोन करो कहाँ रह गया"
    b, said = _picked([text], "reject")
    assert not b.ending and said[-1].endswith("हाँ या नहीं बोलिए।")


def test_model_yes_from_chatter_is_never_his_final_yes():
    text = "मैं अभी दस मिनट में आता हूँ हाँ पक्का ड्राइवर को फ़ोन करो कहाँ रह गया"
    b, said = _picked(["हाँ ठीक है", text], "accept", decision="accept")   # "₹X पक्का?" is pending
    assert said[-1].startswith(SORRY) and not b.outcome()["booked"]


def test_a_yes_and_a_no_together_is_never_left_to_the_model():
    b, said = _picked(["हाँ ठीक है भेज दो नहीं मुझे नहीं करना"], "accept")
    assert said[-1].startswith(SORRY) and not b.outcome()["booked"]
