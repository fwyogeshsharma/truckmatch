from truckmatch.llm import T, set_agent_gender


def test_male_voice_lines_use_male_verbs():
    try:
        set_agent_gender("male")
        assert "बोल रहा हूँ" in T["voice"]["carrier_offer"]
        assert "कॉल करता हूँ" in T["voice"]["voice_bye_silent"]
        assert "आवाज़ नहीं आ रही" in T["voice"]["voice_bye_silent"]     # about the line, not the speaker
        assert "बताता हूँ" in T["voice"]["voice_callback"]
        assert not any("रही हूँ" in v or "ती हूँ" in v for v in T["voice"].values() if isinstance(v, str))
        set_agent_gender("female")
        assert "बोल रही हूँ" in T["voice"]["carrier_offer"]
        assert "बताती हूँ" in T["voice"]["voice_callback"]
    finally:
        set_agent_gender("female")
