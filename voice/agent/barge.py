"""Talk over the agent: may it stop the agent? (step 4 of docs/background-talk-research.md)

People near the owner talk all the time ("चाय ले आओ", "ड्राइवर को फ़ोन करो"), at his loudness. Their words must not
cut the agent off. When speech over the agent is long and loud enough, its first second is turned into words and
the agent stops only for words meant for it: a stop or a no, a hello, a number, or a word about the load / truck.
"हाँ", "हम्म", "अच्छा" (he is listening) and other talk do not stop it.
"""
from __future__ import annotations

import re

from truckmatch.hindi import amounts, normalize
from truckmatch.owner_queries import call_intent

_B = r"[a-z0-9\u0900-\u097f]"

# Stop the agent at once: he wants to speak, or says no.
STOP = ["रुको", "रुकिए", "रुक जाओ", "रुक जा", "ठहरो", "एक मिनट", "एक सेकंड", "सुनो", "सुनिए", "सुनिये", "हैलो", "हेलो",
        "हलो", "बस बस", "नहीं", "नही", "मत", "मना", "गलत",
        "ruko", "rukiye", "ek minute", "suno", "suniye", "hello", "nahi", "nahin", "mat"]
# Words about the load, the truck or the money: talk meant for the agent.
LOAD = ["गाड़ी", "गाडी", "ट्रक", "लोड", "लोडिंग", "अनलोडिंग", "माल", "टन", "चक्का", "चक्के", "चक्की", "भाड़ा", "भाडा",
        "किराया", "रेट", "हज़ार", "हजार", "लाख", "रुपये", "रुपए", "रुपया", "खाली", "बुक", "बुकिंग", "पेमेंट", "एडवांस",
        "बॉडी", "कंटेनर", "ट्रॉला", "ट्रेलर", "फुट", "कहां से", "कहाँ से", "कहां तक", "कहाँ तक", "कितने का",
        "gaadi", "gadi", "truck", "load", "maal", "ton", "bhada", "rate", "hazaar", "hazar", "khali", "book"]
# He is listening: never a reason to stop the agent.
BACKCHANNEL = {"हाँ", "हां", "हा", "हाँजी", "हांजी", "जी", "हम्म", "हम", "हूँ", "हूं", "अच्छा", "अच्छाजी", "ठीक",
               "है", "ओके", "ok", "okay", "haan", "han", "ji", "hmm", "accha", "achha", "theek", "hai", "बोलिए", "बोलो"}


def _has(low: str, words: list[str]) -> bool:
    return any(re.search(rf"(?<!{_B}){re.escape(normalize(w))}(?!{_B})", low) for w in words)


def meant_for_agent(text: str) -> bool:
    """True: the words may stop the agent. False: listening sounds or other talk (the agent goes on)."""
    low = normalize(text).strip()
    if not low:
        return False
    words = re.findall(rf"{_B}+", low)
    if words and all(w in BACKCHANNEL for w in words):
        return False
    if _has(low, STOP) or _has(low, LOAD):
        return True
    if re.search(r"\d", low) or amounts(text):
        return True
    return call_intent(text) is not None              # "सुनाई नहीं दे रहा", "कौन बोल रहा है", a question about the load
