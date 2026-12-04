import pytest


@pytest.fixture(autouse=True)
def no_live_global_voices(monkeypatch):
    """Tests never reach the real Global Voices site; a test can patch search_feed itself.

    Online search is on by default in the app, so tests switch it off unless they turn it on themselves.
    """
    from backend import globalvoices_live
    monkeypatch.setattr(globalvoices_live, "search_feed", lambda lemma: [])
    monkeypatch.setenv("WORDWELL_LIVE_SEARCH", "0")
