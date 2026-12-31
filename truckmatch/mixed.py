"""A reply mixed with people talking near the owner: the pieces of it that carry an answer.

The ears write everyone's words in one line ("खाना खाया क्या हाँ ठीक है भेज दो ड्राइवर को फ़ोन करो"). Our own rules find
the short pieces with important words (a yes, a no, a price, "truck not free", a question about the load) and say what
each piece means. The model then only picks which piece, if any, is the owner answering the agent
(TruckMatchLLM.pick_piece): it never reads the meaning itself, so it cannot invent one.
"""
from __future__ import annotations

from truckmatch.llm import _QUESTIONS, classify_reply
from truckmatch.owner_queries import call_intent

MAX_WORDS = 5          # a piece is at most this many words (then one word of context each side)


def _kind(words: str) -> str | None:
    """What a short piece means by our rules: accept | reject | counter | not_free | question:<key> | None."""
    intent = call_intent(words)
    if intent == "not_free":
        return "not_free"
    if intent in _QUESTIONS:
        return f"question:{intent}"
    if intent is not None:
        return None                              # "wait", "who", "busy" ...: not picked from chatter
    decision = classify_reply(words)[0]
    return decision if decision in ("accept", "reject", "counter") else None


def pieces(text: str) -> list[dict]:
    """The pieces of a mixed reply that carry an answer, in order: [{"kind", "core", "words"}], one per meaning."""
    w = text.split()
    best: dict[str, tuple[int, int]] = {}         # kind -> (start, end) of its shortest, earliest piece
    for n in range(1, MAX_WORDS + 1):
        for i in range(0, len(w) - n + 1):
            k = _kind(" ".join(w[i:i + n]))
            if k and k not in best:
                best[k] = (i, i + n)
    out = []
    for k, (i, j) in sorted(best.items(), key=lambda kv: kv[1][0]):
        out.append({"kind": k, "core": " ".join(w[i:j]),                 # the words our rules read
                    "words": " ".join(w[max(i - 1, 0):j + 2])})           # with context, shown to the model
    return out
