from truckmatch.rewrite import canonical, cities_in, looks_like_posting, reparse

T = "jaipur to kanpur 25ton truck needed for solar pannal transportation"


def test_model_reading_becomes_the_parsers_wording():
    r = {"kind": "load", "origin": "jaipur", "destination": "kanpur", "weight_tonnes": 25, "truck_type": None,
         "material": "solar panel"}
    assert canonical(T, r) == "Need truck jaipur to kanpur 25 ton material solar panel"


def test_a_value_the_user_never_wrote_is_refused():
    base = {"kind": "load", "origin": "jaipur", "destination": "kanpur", "weight_tonnes": 25}
    assert canonical(T, {**base, "destination": "delhi"}) is None          # city not in the message
    assert canonical(T, {**base, "weight_tonnes": 30}) is None             # weight not in the message
    assert canonical(T, {"kind": "none"}) is None


def test_truck_posting():
    t = "my 32ft container is empty in pune, want load towards delhi"
    r = {"kind": "truck", "current_city": "pune", "going_to": "delhi", "capacity_tonnes": None, "truck_type": "container"}
    assert canonical(t, r) == "Gaadi khali container at pune return delhi"


def test_kg_and_date_words_kept():
    t = "kal pune se mumbai 18000 kg maal bhejna hai truck chahiye"
    r = {"kind": "load", "origin": "pune", "destination": "mumbai", "weight_tonnes": 18}
    assert canonical(t, r) == "Need truck pune to mumbai 18 ton kal"


def test_gate_is_local_and_cheap():
    assert looks_like_posting(T) and not looks_like_posting("hi there") and cities_in("kanpur to jaipur") == 2


class Off:
    online = False


def test_model_off_gives_nothing():
    assert reparse(Off(), T) == (None, None, None)


class Say:
    online = True

    def __init__(self, out):
        self.out = out

    def _ask(self, prompt, as_json=False, timeout=None):
        return self.out


def test_end_to_end_with_a_fake_model():
    out = '{"kind":"load","origin":"jaipur","destination":"kanpur","weight_tonnes":25,"material":"solar panel"}'
    kind, rec, issue = reparse(Say(out), T, "Ravi")
    assert kind == "load" and rec.origin == "jaipur" and rec.destination == "kanpur" and rec.weight_tonnes == 25
    assert rec.notes == T                                                   # the user's own words are kept
    assert reparse(Say('{"kind":"load","origin":"jaipur","destination":"kanpur","weight_tonnes":99}'), T) == (None, None, None)
    assert reparse(Say("not json"), T) == (None, None, None)


def test_a_load_provider_is_never_turned_into_an_empty_truck(monkeypatch):
    """Qwen read "need truck mumbai to delhi" as an empty truck at Mumbai (22 Dec): it must stay a load."""
    import truckmatch.api as api

    class Qwen:
        online, local = True, True

        def _ask(self, prompt, as_json=False, timeout=None):
            return '{"kind": "truck", "current_city": "mumbai", "going_to": "delhi", "capacity_tonnes": null}'
    monkeypatch.setattr(api.co, "llm", Qwen())
    kind, rec, issue = api._parse("need truck mumbai to delhi", "test")
    assert kind == "load" and rec is None and issue["problems"][0] == "weight missing"
    kind, rec, _ = api._parse("my truck is empty in pune", "test")          # a real empty truck still works
    assert kind == "truck" and rec.current_city == "pune"
