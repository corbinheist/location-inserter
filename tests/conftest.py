import pytest

import insert_location


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Keep every test's cache and log out of the real home directory."""
    monkeypatch.setattr(insert_location, "CACHE_FILE", str(tmp_path / "cache" / "last.json"))
    monkeypatch.setattr(insert_location, "LOG_FILE", str(tmp_path / "state" / "log.jsonl"))
    monkeypatch.delenv("LOCATION_INSERTER_LLA", raising=False)
    monkeypatch.setattr(insert_location, "OVERRIDE_FILE", str(tmp_path / "no-override"))
    monkeypatch.setattr(
        insert_location, "LOOKUP_CACHE_FILE", str(tmp_path / "cache" / "lookups.json")
    )
    return tmp_path
