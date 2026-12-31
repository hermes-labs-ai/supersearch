"""Tests for antidetect helpers (UA pool, header randomization, jitter)."""

from supersearch import antidetect


def test_user_agent_pool_has_at_least_20_entries():
    # The spec calls for 20+ real browser UAs.
    assert len(antidetect.USER_AGENTS) >= 20


def test_user_agent_pool_has_no_python_requests_strings():
    # `python-requests/X.X.X` instantly flags as automated. Pool must be clean.
    for ua in antidetect.USER_AGENTS:
        assert "python-requests" not in ua.lower()
        assert "curl/" not in ua.lower()


def test_random_user_agent_is_from_pool():
    for _ in range(20):
        ua = antidetect.random_user_agent()
        assert ua in antidetect.USER_AGENTS


def test_random_headers_includes_required_fields():
    h = antidetect.random_headers()
    for key in ("User-Agent", "Accept", "Accept-Language", "Accept-Encoding"):
        assert key in h
        assert h[key]


def test_random_headers_referer_optional():
    no_ref = antidetect.random_headers()
    assert "Referer" not in no_ref
    with_ref = antidetect.random_headers(referer="https://example.com")
    assert with_ref["Referer"] == "https://example.com"
    # Sec-Fetch-Site changes shape with referer
    assert with_ref["Sec-Fetch-Site"] == "cross-site"
    assert no_ref["Sec-Fetch-Site"] == "none"


def test_random_headers_actually_varies():
    # Across 50 calls we should see at least a couple of distinct UAs.
    uas = {antidetect.random_headers()["User-Agent"] for _ in range(50)}
    assert len(uas) >= 3


def test_jitter_sleeps_within_window(monkeypatch):
    slept = []
    monkeypatch.setattr(antidetect.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(antidetect.random, "uniform", lambda a, b: (a + b) / 2)
    antidetect.jitter(0.5, 1.5)
    assert slept == [1.0]


def test_jitter_zero_window_is_noop(monkeypatch):
    # Both <= 0 should not call sleep at all
    called = []
    monkeypatch.setattr(antidetect.time, "sleep", lambda s: called.append(s))
    antidetect.jitter(0.0, 0.0)
    assert called == []


def test_jitter_negative_min_clamped(monkeypatch):
    # Negative lower bound must be clamped to 0
    slept = []
    monkeypatch.setattr(antidetect.time, "sleep", lambda s: slept.append(s))
    captured = {}

    def fake_uniform(a, b):
        captured["lo"] = a
        captured["hi"] = b
        return a
    monkeypatch.setattr(antidetect.random, "uniform", fake_uniform)
    antidetect.jitter(-1.0, 0.5)
    assert captured["lo"] == 0.0
    assert captured["hi"] == 0.5
