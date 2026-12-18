"""TruckMatch voice agent: Pipecat pipeline that phones truck owners in Hindi.

    owner audio -> HindiTurnTaker (Silero VAD + Smart Turn v3 + "sounds unfinished" + ears) -> TruckMatchBrain
                (Coordinator) -> Mouth (TTS service) -> transport output
"""
