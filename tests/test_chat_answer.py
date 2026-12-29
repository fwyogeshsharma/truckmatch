from datetime import date

from truckmatch.agents import Coordinator, Deal
from truckmatch.chat_answer import answer, build_context, is_question, numbers_ok, _history
from truckmatch.schemas import Load


class FakeLLM:
    online = True

    def __init__(self, reply):
        self.reply, self.seen = reply, None

    def chat_answer(self, q, data, history=None):
        self.seen = data
        return self.reply

    def speak(self, key, lang, **f):
        return key


def _co(reply):
    co = Coordinator.__new__(Coordinator)
    co.llm, co.trucks = FakeLLM(reply), {}
    L = Load(load_id="L1", shipper_id="S1", shipper_name="Apex", phone="9111111111", origin="pune", destination="chennai",
             weight_tonnes=12, truck_type="container", pickup_date=date(2026, 12, 25), material="paint")
    d = Deal(load=L, state="searching", band=(40000, 48000, 52000), ceiling=52000)
    d.price = 48000
    co.deals = {"L1": d}
    _history.clear()
    return co


def test_numbers_must_come_from_the_data():
    assert numbers_ok("12 tonnes, Rs 48,000", '{"w": 12, "p": 48000}')
    assert not numbers_ok("Rs 45,000 ho jayega", '{"w": 12, "p": 48000}', "rate kya hai")


def test_answer_passes_and_is_remembered():
    co = _co("Aapka Pune to Chennai load 12 tonnes ka hai, abhi searching.")
    assert "12 tonnes" in answer(co, "9111111111", "mera load kaisa chal raha hai?")
    assert len(_history["9111111111"]) == 1


def test_invented_price_is_dropped():
    co = _co("Aapka load 45000 mein ho gaya")
    assert answer(co, "9111111111", "payment kab milega?") is None


def test_model_never_sees_band_or_ceiling_or_strangers_data():
    co = _co("ok")
    ctx = str(build_context(co, "9111111111"))
    assert "52000" not in ctx and "40000" not in ctx and "ceiling" not in ctx and "band" not in ctx
    assert build_context(co, "9222222222") == {"loads_I_posted": [], "loads_offered_to_my_trucks": []}


def test_off_model_gives_none():
    co = _co("x")
    co.llm.online = False
    assert answer(co, "9111111111", "payment kab milega?") is None


def test_common_questions_are_exact_and_need_no_model():
    co = _co("INVENTED")
    co.llm.online = False
    a = answer(co, "9111111111", "what is the status of my load?")
    assert "Pune → Chennai" in a and "12" in a and "none booked yet" in a and "INVENTED" not in a
    h = answer(co, "9111111111", "mera load ka status kya hai?")                 # Hinglish in, Hinglish out
    assert "Pune → Chennai" in h and "book nahi hua" in h and "INVENTED" not in h
    assert "48,000" in answer(co, "9111111111", "price kya hai?")
    assert "12 tonnes" in answer(co, "9111111111", "what is the weight in tonne?")
    t = answer(co, "9111111111", "kitne tonne ka hai aur kab load hoga?")
    assert "12 ton" in t and "25 Dec 2026" in t and "48" not in t       # "kitne tonne" is not a price question
    assert "No truck is booked" in answer(co, "9111111111", "which truck is booked?")


def test_price_none_is_said_plainly():
    co = _co("x")
    co.deals["L1"].price = None
    assert "No price agreed yet" in answer(co, "9111111111", "what is the price?")
    co.deals["L1"].band = (0, 0, 0)                                    # no market range known either
    assert "No price has been agreed" in answer(co, "9111111111", "what is the price?")


def test_off_topic_gets_a_polite_freight_only_line_not_the_data_path():
    co = _co("Rain tomorrow")
    co.llm.small_talk = lambda t, h=None: ""            # model says nothing: the fixed line is used
    a = answer(co, "9111111111", "weather kaisa hai?")
    assert "sirf trucks aur loads" in a and co.llm.seen is None


def test_hi_gets_a_greeting_from_the_model_or_a_fixed_line():
    co = _co("x")
    co.llm.small_talk = lambda t, h=None: "Hello! Tell me your load."
    assert answer(co, "9111111111", "hi") == "Hello! Tell me your load."
    co.llm.small_talk = lambda t, h=None: "Sure, 45000 is fine, booked"       # a number the user never gave: dropped
    assert "Tez Setu" in answer(co, "9111111111", "hello")
    co.llm.online = False
    assert "Tez Setu" in answer(co, "9111111111", "hi")
    assert "Tez Setu" in answer(co, "9111111111", "namaste")
    assert "Koi baat nahi" in answer(co, "9111111111", "shukriya")


def test_leaked_prompt_words_are_dropped():
    co = _co("FACTS mein ye nahi hai")
    assert answer(co, "9111111111", "payment kab milega?") is None


def test_is_question():
    assert is_question("mera load kahan hai") and is_question("status?") and not is_question("Need truck Pune Delhi 10 ton")


def test_hinglish_question_gets_hinglish_answer_and_trucks_plural():
    co = _co("x")
    co.llm.online = False
    assert "book nahi hua" in answer(co, "9111111111", "mera load kahan tak pahuncha?")
    assert "0 truck owner se baat" in answer(co, "9111111111", "kitne trucks se baat hui?")
