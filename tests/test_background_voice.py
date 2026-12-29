"""Background talk: a voice much quieter than the owner's own is someone near him, not his answer."""
import asyncio

import numpy as np
import pytest

from voice import call_settings as cfg
from voice.agent.turn import HindiTurnTaker


class _Ears:
    async def hear(self, audio, sr):
        return "", 0.0


@pytest.fixture
def tt(monkeypatch):
    t = HindiTurnTaker.__new__(HindiTurnTaker)          # no models: only the loudness rules are tested
    t.owner_db, t.ignored_quiet, t.empty_turns, t.floor, t.voiced = None, 0, 0, [], []
    t.owner_levels, t.quiet_streak, t.chunk_secs, t.forced_turns = [], 0, 0.032, 0
    t.bot_chunks = t.bot_voiced = 0
    return t


def _chunk(amp):
    return (np.ones(1600) * amp).astype(np.int16).tobytes()


def test_loudness_of_a_chunk():
    assert HindiTurnTaker._db(_chunk(3277)) == pytest.approx(-20, abs=0.1)      # a tenth of full scale


def test_much_quieter_than_the_owner_is_someone_else(tt):
    assert not tt._too_quiet(-30)                         # before the owner spoke: any normal voice is taken
    tt.owner_db = -20.0
    assert not tt._too_quiet(-27)                         # a bit quieter: still the owner
    assert tt._too_quiet(-20 - cfg.QUIET_BELOW_OWNER_DB - 1)


def test_too_faint_is_never_the_owner(tt):
    assert tt._too_quiet(cfg.MIN_SPEECH_DBFS - 1)


def test_noisy_call(tt):
    assert not tt.noisy()
    tt.ignored_quiet = 1
    assert tt.noisy() and tt.noise_info()["ignored_quiet_turns"] == 1
    tt.ignored_quiet, tt.floor = 0, [-30.0] * 30           # loud background while the owner is silent
    assert tt.noisy()


def test_a_quiet_voice_asks_the_owner_to_repeat_but_not_every_time(monkeypatch):
    from voice.agent.brain import TruckMatchBrain
    b = TruckMatchBrain.__new__(TruckMatchBrain)
    said, events = [], []

    async def say(text, why=""):
        said.append(text)
    b._say, b._cancel_timer = say, lambda: None
    b.log = type("L", (), {"add": lambda self, who, text, **k: events.append(text)})()
    b.ending, b.agent_talking, b.quiet_asks = False, False, []
    clock = [100.0]
    monkeypatch.setattr("voice.agent.brain.time.monotonic", lambda: clock[0])
    asyncio.run(b._quiet_voice())
    assert said == ["माफ़ कीजिए, आपकी आवाज़ साफ़ नहीं आई। ज़रा फ़ोन के पास आकर फिर से बोलिए।"]
    clock[0] += 5                                            # chatter again soon after: ignored quietly
    asyncio.run(b._quiet_voice())
    assert len(said) == 1 and events == ["quiet background voice ignored"]
    clock[0] += cfg.QUIET_ASK_REPEAT_GAP_SECS
    asyncio.run(b._quiet_voice())
    clock[0] += cfg.QUIET_ASK_REPEAT_GAP_SECS
    asyncio.run(b._quiet_voice())                            # the limit for one call is reached
    assert len(said) == cfg.QUIET_ASK_REPEAT_MAX
    b.quiet_asks, b.agent_talking = [], True                 # never over the agent's own speech
    asyncio.run(b._quiet_voice())
    assert len(said) == cfg.QUIET_ASK_REPEAT_MAX


def test_before_the_owner_answers_the_loudest_voice_is_his(tt):
    tt.voiced = [-40.0] * 900 + [-40.0] * 110 + [-20.0] * 50   # 30 s of chatter, then 1.6 s of the owner
    assert tt._owner_ref() == pytest.approx(-20) and tt._too_quiet(-40) and not tt._too_quiet(-22)


def test_one_loud_bystander_turn_does_not_move_the_owner_level(tt):
    for level in (-25.0, -24.0, -5.0):                      # two owner replies, then one very loud one
        tt._taken_turn(level, "हाँ")
    assert tt.owner_db == pytest.approx(-24) and not tt._too_quiet(-26)   # the owner is still heard


def test_quiet_turns_in_a_row_learn_the_owner_level_again(tt):
    tt._taken_turn(-15.0, "हाँ")
    for _ in range(cfg.QUIET_RELEARN_AFTER - 1):
        tt._quiet_turn()
    assert tt.owner_db == -15.0
    tt._quiet_turn()                                        # he moved the phone away: not deaf to him for ever
    assert tt.owner_db is None and tt.ignored_quiet == cfg.QUIET_RELEARN_AFTER


def test_a_gap_inside_a_word_is_not_cut_out(tt):
    """ "हाँ पक्का": the silent "क्क" (30-50 dB down for a few chunks) must not split the word into pieces."""
    tt.owner_db, tt.recent_power = -11.0, []
    levels = [-14.9, -12.2, -14.8, -14.8, -16.0, -18.0, -41.3, -65.0, -21.6, -15.2, -16.0, -19.0]
    gated = []
    for lv in levels:
        tt.recent_power = (tt.recent_power + [10 ** (lv / 10)])[-9:]
        gated.append(tt._too_quiet(10 * np.log10(np.mean(tt.recent_power))))
    assert not any(gated), gated


def test_background_talk_is_told_by_speech_while_the_agent_talks(tt):
    tt.bot_chunks, tt.bot_voiced = 200, 3                  # a quiet room: nothing over the agent
    assert not tt.background_talk() and not tt.noisy()
    tt.bot_voiced = 120                                     # people talking all the time
    assert tt.background_talk() and tt.noisy()
    tt.bot_chunks, tt.bot_voiced = 20, 20                   # too little heard yet to judge
    assert not tt.background_talk()
