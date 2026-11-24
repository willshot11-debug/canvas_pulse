"""Tests for summarize.py — the Gemini slide-summary pipeline (v14).

Summaries are the v2 path: one server-side free key, cache-first per
(course_id, file_id, file version), a daily cap guard, and a fail-soft
fallback to the extractive study guide. Until v14 it had zero coverage —
a regression in the cache key, the cap, or the failure path would have
silently cost LLM calls or dropped the section. These tests pin the
config, the API call, and the cache-first flow with stubbed HTTP —
no network, no Gemini key, no Canvas calls.
"""
import requests

import summarize
from db import count_summaries_today
from db import get_summary
from db import save_summary


# ---------------------------------------------------------------- helpers

class _FakeResp:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


def _gemini_payload(text):
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


def _set_key(monkeypatch, value="test-key"):
    monkeypatch.setenv("GEMINI_API_KEY", value)


# ---------------------------------------------------------------- config

def test_get_key_absent(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert summarize.get_key() is None


def test_get_key_present(monkeypatch):
    _set_key(monkeypatch)
    assert summarize.get_key() == "test-key"


def test_daily_cap_default(monkeypatch):
    monkeypatch.delenv("GEMINI_DAILY_CAP", raising=False)
    assert summarize.daily_cap() == 1000


def test_daily_cap_env_override(monkeypatch):
    monkeypatch.setenv("GEMINI_DAILY_CAP", "50")
    assert summarize.daily_cap() == 50


def test_daily_cap_invalid_env_falls_back(monkeypatch):
    monkeypatch.setenv("GEMINI_DAILY_CAP", "not-a-number")
    assert summarize.daily_cap() == 1000


# ------------------------------------------------------- gemini_generate

def test_gemini_generate_joins_parts(monkeypatch):
    calls = {}

    def fake_post(url, params=None, json=None, timeout=None):
        calls["url"] = url
        calls["params"] = params
        calls["json"] = json
        return _FakeResp(200, {"candidates": [{"content": {"parts": [
            {"text": "First idea. "}, {"text": "Second idea."}]}}]})

    monkeypatch.setattr(summarize.requests, "post", fake_post)
    out = summarize.gemini_generate("k", "prompt")
    assert out == "First idea. Second idea."
    assert "gemini-2.5-flash" in calls["url"]
    assert calls["params"] == {"key": "k"}
    assert calls["json"]["contents"][0]["parts"][0]["text"] == "prompt"


def test_gemini_generate_non_200_returns_none(monkeypatch):
    monkeypatch.setattr(summarize.requests, "post",
                        lambda *a, **k: _FakeResp(429, {}))
    assert summarize.gemini_generate("k", "prompt") is None


def test_gemini_generate_empty_reply_returns_none(monkeypatch):
    monkeypatch.setattr(summarize.requests, "post",
                        lambda *a, **k: _FakeResp(200, {"candidates": []}))
    assert summarize.gemini_generate("k", "prompt") is None
    monkeypatch.setattr(
        summarize.requests, "post",
        lambda *a, **k: _FakeResp(
            200, {"candidates": [{"content": {"parts": [{"text": "  "}]}}]}))
    assert summarize.gemini_generate("k", "prompt") is None


def test_gemini_generate_request_error_returns_none(monkeypatch):
    def boom(*a, **k):
        raise requests.exceptions.ConnectTimeout("timed out")

    monkeypatch.setattr(summarize.requests, "post", boom)
    assert summarize.gemini_generate("k", "prompt") is None


# -------------------------------------------------------- summarize_file

def test_summarize_empty_text_never_calls_api(monkeypatch):
    _set_key(monkeypatch)
    monkeypatch.setattr(summarize, "_call_gemini",
                        lambda *a: (_ for _ in ()).throw(AssertionError()))
    assert summarize.summarize_file("1", "f1", "v1", "") is None
    assert summarize.summarize_file("1", "f1", "v1", "   \n") is None


def test_summarize_cache_hit_skips_api(monkeypatch):
    _set_key(monkeypatch)
    save_summary("1", "f1", "v1", "cached summary", "gemini-2.5-flash")
    monkeypatch.setattr(summarize, "_call_gemini",
                        lambda *a: (_ for _ in ()).throw(AssertionError()))
    assert summarize.summarize_file("1", "f1", "v1", "slide text") == \
        "cached summary"


def test_summarize_no_key_returns_none(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    called = []
    monkeypatch.setattr(summarize, "_call_gemini",
                        lambda *a: called.append(True) or "x")
    assert summarize.summarize_file("1", "f1", "v1", "slide text") is None
    assert called == []


def test_summarize_success_saves_to_cache(monkeypatch):
    _set_key(monkeypatch)
    monkeypatch.setattr(summarize, "_call_gemini",
                        lambda key, text: "fresh summary")
    out = summarize.summarize_file("1", "f1", "v1", "slide text")
    assert out == "fresh summary"
    assert get_summary("1", "f1", "v1") == "fresh summary"
    assert count_summaries_today() == 1


def test_summarize_api_failure_returns_none_and_saves_nothing(monkeypatch):
    _set_key(monkeypatch)
    monkeypatch.setattr(summarize, "_call_gemini", lambda *a: None)
    assert summarize.summarize_file("1", "f1", "v1", "slide text") is None
    assert get_summary("1", "f1", "v1") is None
    assert count_summaries_today() == 0


def test_summarize_cap_reached_skips_api(monkeypatch):
    _set_key(monkeypatch)
    monkeypatch.setenv("GEMINI_DAILY_CAP", "1")
    save_summary("1", "other", "v1", "yesterday's work",
                 "gemini-2.5-flash")
    called = []
    monkeypatch.setattr(summarize, "_call_gemini",
                        lambda *a: called.append(True) or "x")
    assert summarize.summarize_file("1", "f1", "v1", "slide text") is None
    assert called == []


def test_summarize_reupload_invalidates_cache(monkeypatch):
    _set_key(monkeypatch)
    save_summary("1", "f1", "v1", "old summary", "gemini-2.5-flash")
    calls = []
    monkeypatch.setattr(summarize, "_call_gemini",
                        lambda key, text: calls.append(text) or "new summary")
    out = summarize.summarize_file("1", "f1", "v2", "revised slide text")
    assert out == "new summary"
    assert calls == ["revised slide text"]
    assert get_summary("1", "f1", "v2") == "new summary"


def test_call_gemini_truncates_long_text_and_prompts_honestly(monkeypatch):
    captured = {}
    def fake_generate(key, prompt):
        captured["prompt"] = prompt
        return "ok"

    monkeypatch.setattr(summarize, "gemini_generate", fake_generate)
    long_text = "x" * (summarize.MAX_TEXT_CHARS + 5000)
    out = summarize._call_gemini("k", long_text)
    assert out == "ok"
    prompt = captured["prompt"]
    assert "Only use what is in the slides" in prompt
    assert "x" * (summarize.MAX_TEXT_CHARS + 1) not in prompt
    assert "x" * summarize.MAX_TEXT_CHARS in prompt
