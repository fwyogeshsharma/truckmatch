import os

os.environ["TRUCKMATCH_DB"] = "off"        # tests never write into the real database (tests/test_db.py uses its own)

import pytest


@pytest.fixture(autouse=True)
def company_files_in_a_temp_folder(tmp_path, monkeypatch):
    """No test may write into the real docs/companies/*.md or logs/field_executive_alerts.jsonl."""
    from truckmatch import companies
    monkeypatch.setattr(companies, "DOCS", tmp_path / "companies")
    monkeypatch.setattr(companies, "ALERTS", tmp_path / "field_executive_alerts.jsonl")


@pytest.fixture(autouse=True)
def _chat_files_in_tmp(tmp_path, monkeypatch):
    """Chat lines and state go to a temp folder in tests, never to logs/chats."""
    from truckmatch import chat_record
    monkeypatch.setattr(chat_record, "DIR", tmp_path / "chats")


@pytest.fixture(autouse=True)
def _call_queue_in_tmp(tmp_path, monkeypatch):
    """The saved call queue goes to a temp folder in tests, never to logs/call_queue."""
    from truckmatch import api
    monkeypatch.setattr(api.call_queue, "store", tmp_path / "call_queue")
