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
    tt.voiced = [-40.0] * 80 + [-20.0] * 20                # chatter, then the owner's louder voice
    assert tt._owner_ref() == pytest.approx(-20) and tt._too_quiet(-40) and not tt._too_quiet(-22)
