from truckmatch.hindi import spoken_facts
from truckmatch.ingest import find_material, parse_message


def test_solar_structure_and_wire_are_known_goods():
    assert find_material("need truck pune to delhi 12 ton solar structure") == "solar structure"
    assert find_material("12 ton wire jaipur to kanpur") == "wire"
    assert find_material("material solar structures kal") == "solar structures"
    assert find_material("12 ton solar panel") == "solar panel"                 # still there
    assert find_material("need truck pune to delhi 12 ton") == "general"


def test_posting_keeps_the_goods():
    _, load, _ = parse_message("Need truck jaipur to kanpur 25 ton solar structure", "x")
    assert load.material == "solar structure"
    _, load, _ = parse_message("Need truck jaipur to kanpur 25 ton wire", "x")
    assert load.material == "wire"


def test_the_voice_says_them_in_hindi():
    assert spoken_facts({"material": "solar structure"})["material"] == "सोलर स्ट्रक्चर"
    assert spoken_facts({"material": "Wire"})["material"] == "वायर"
