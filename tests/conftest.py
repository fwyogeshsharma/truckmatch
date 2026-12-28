import os

os.environ["TRUCKMATCH_DB"] = "off"        # tests never write into the real database (tests/test_db.py uses its own)

import pytest


@pytest.fixture(autouse=True)
def company_files_in_a_temp_folder(tmp_path, monkeypatch):
    """No test may write into the real docs/companies/*.md or logs/field_executive_alerts.jsonl."""
    from truckmatch import companies
    monkeypatch.setattr(companies, "DOCS", tmp_path / "companies")
    monkeypatch.setattr(companies, "ALERTS", tmp_path / "field_executive_alerts.jsonl")
