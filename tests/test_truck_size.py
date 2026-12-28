"""First call: the owner is asked if he has the truck wanted (size and type); a company's own sizes are enforced."""
import pytest

from truckmatch import companies
from truckmatch.llm import LLM, T

V = companies.truck_verdict


@pytest.mark.parametrize("text, want", [
    ("हाँ 25 टन है", "fits"), ("पच्चीस टन", "fits"), ("18 ton open body", "fits"), ("9 ton", "fits"), ("चौदह चक्के की गाड़ी", "fits"),
    ("12 wheeler", "fits"), ("तीस टन है", "nofit"), ("12 ton", "nofit"), ("20 ton", "nofit"), ("दस चक्के", "nofit"),
    ("container hai", "nofit"), ("कंटेनर है", "nofit"), ("ट्रेलर", "nofit"), ("हाँ चलेगा", None), ("ठीक है", None)])
def test_berger_takes_9_18_25_ton_or_12_to_14_wheel_open_body(text, want):
    assert V("Berger", text) == want


@pytest.mark.parametrize("text, want", [("चालीस टन", "fits"), ("10 ton", "fits"), ("पचास टन है", "nofit"), ("आठ टन", "nofit"),
                                        ("container", "nofit"), ("हाँ", None)])
def test_bajrang_wire_takes_10_to_40_ton_open_body(text, want):
    assert V("Bajrang Wire", text) == want


@pytest.mark.parametrize("text, want", [("बीस फुट", "fits"), ("17 feet", "fits"), ("40 ft", "fits"), ("पंद्रह फीट", "nofit"),
                                        ("45 feet", "nofit"), ("trailer hai", "nofit"), ("डाला गाड़ी है", None)])
def test_raydean_takes_17_to_40_feet_open_daala(text, want):
    assert V("Raydean", text) == want


def test_a_plain_yes_or_no_counts_only_after_the_question_was_asked():
    assert V("Berger", "हाँ", "accept") is None                              # his yes to the offer is not an answer yet
    assert V("Berger", "हाँ", "accept", asked=True) == "fits"
    assert V("Berger", "नहीं", "reject", asked=True) == "nofit"
    assert V("Berger", "भाड़ा बढ़ाओ", "counter", asked=True) is None         # a counter is not an answer: ask again
    assert V("Berger", "पता नहीं", "reject", asked=True) is None             # "I don't know" is not a no


def test_a_company_without_sizes_only_goes_by_his_yes_or_no():
    for company in ("Acme", ""):
        assert V(company, "हाँ", "accept", asked=True) == "fits" and V(company, "नहीं है", "reject", asked=True) == "nofit"
        assert V(company, "हाँ 50 टन है", "accept") is None                  # nothing to check a size against


def test_sizes_are_read_from_words_and_digits():
    assert companies.sizes_in("पच्चीस टन और बारह चक्के") == [(25.0, "tonnes"), (12.0, "wheels")]
    assert companies.sizes_in("25ton 20 feet") and companies.sizes_in("बीस फीट") == [(20.0, "feet")]
    assert companies.sizes_in("हाँ चलेगा") == [] and companies.sizes_in("") == []


def test_each_company_asks_in_its_own_words_and_the_rest_from_the_load():
    assert [companies.truck_ask_key(c) for c in ("Berger", "Bajrang Wire", "Raydean", "Acme", "")] == [
        "q_have_truck_berger", "q_have_truck_bajrang", "q_have_truck_raydean", "q_have_truck", "q_have_truck"]
    for k in ("q_have_truck_berger", "q_have_truck_bajrang", "q_have_truck_raydean", "q_have_truck", "truck_no_fit"):
        assert k in T["voice"]
    said = LLM().speak("q_have_truck", "voice", weight=12, truck="open_body")
    assert "बारह टन" in said and "ओपन बॉडी" in said and "{" not in said
    assert "नौ, अठारह या पच्चीस टन" in T["voice"]["q_have_truck_berger"] and "सत्रह से चालीस फ़ुट" in T["voice"]["q_have_truck_raydean"]


def test_the_md_says_the_size_is_checked():
    for company, must in (("Berger", "9, 18 or 25 ton"), ("Bajrang Wire", "10 to 40 ton"), ("Raydean", "17 to 40 feet")):
        companies.sync_standing(company)
        text = companies.md_path(company).read_text(encoding="utf-8")
        assert "Truck size is checked on the first call" in text and must in text
