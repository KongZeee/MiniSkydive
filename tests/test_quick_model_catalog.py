"""Offline model discovery. No real profile, key, browser, inference or desktop."""

import asyncio
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from windows.quick import model_catalog as catalog

URL = "https://fixture.invalid/prefix/v1"


def fetch(handler, url=URL, dialect="deepseek", key="fixture-secret"):
    return asyncio.run(catalog.fetch(url, dialect, key, transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize(
    "base,protocol,expected",
    [
        (URL + "/", "deepseek", URL + "/models"),
        (URL + "/models", "deepseek", URL + "/models"),
        (URL + "/chat/completions", "deepseek", URL + "/models"),
        ("https://api.deepseek.com", "deepseek", "https://api.deepseek.com/v1/models"),
        ("http://[::1]:1234/v1", "deepseek", "http://[::1]:1234/v1/models"),
        ("wss://fixture.invalid/v1/realtime", "openai_realtime", "https://fixture.invalid/v1/models"),
        ("ws://localhost:2000/api/realtime", "openai_realtime", "http://localhost:2000/api/models"),
    ],
)
def test_paths(base, protocol, expected):
    assert catalog.models_url(base, protocol) == expected


@pytest.mark.parametrize(
    "base",
    [
        "",
        "file:///tmp",
        "http://",
        "https://a:b@fixture.invalid",
        URL + "?token=x",
        URL + "#bad",
        "http://a:aa",
        "http://bad\\@fixture.invalid",
        "http://abc\n.example",
        "http://[bad",
        "http://host%2f",
    ],
)
def test_bad_endpoint_never_requested(base):
    handler = Mock()
    with pytest.raises(catalog.CatalogError, match="url"):
        fetch(handler, url=base)
    handler.assert_not_called()


@pytest.mark.parametrize(
    "other", [URL + "-copy", URL.replace("https", "http"), URL.replace("fixture", "elsewhere")]
)
def test_saved_credentials_bound_to_endpoint_and_protocol(other):
    secret = "do-not-expose"
    assert catalog.saved_key(URL + "/", "deepseek", URL, "deepseek", secret) == secret
    assert catalog.saved_key(other, "deepseek", URL, "deepseek", "") == ""
    with pytest.raises(catalog.CatalogError, match="key"):
        catalog.saved_key(other, "deepseek", URL, "deepseek", secret)
    with pytest.raises(catalog.CatalogError, match="key"):
        catalog.saved_key(URL, "gemini_live", URL, "deepseek", secret)


def test_get_no_body_sorted_unique_and_plain_ids():
    def handler(req):
        assert req.method == "GET" and not req.content and req.url == URL + "/models"
        assert req.headers["Authorization"] == "Bearer fixture-secret"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "zeta"},
                    {"id": "acme/Abc:7b"},
                    {"id": "zeta"},
                    {"id": None},
                    {"id": "fixture-secret"},
                    "name\nbad",
                    "测试",
                    "<img>",
                    "x" * 300,
                    "A",
                ]
            },
        )

    assert fetch(handler) == ["A", "acme/Abc:7b", "zeta"]


def test_keyless_local_api():
    def handler(req):
        assert "Authorization" not in req.headers
        return httpx.Response(200, json={"models": [{"name": "test:7b"}]})

    assert fetch(handler, "http://127.0.0.1:8000/v1", key="") == ["test:7b"]


def test_gemini_pagination_never_follows_a_different_url():
    calls = []

    def handler(req):
        calls.append(req)
        assert req.url.host == "fixture.invalid" and req.url.path == "/v1beta/models"
        assert req.headers["x-goog-api-key"] == "fixture-secret"
        assert "Authorization" not in req.headers and "fixture-secret" not in str(req.url)
        if len(calls) == 1:
            return httpx.Response(
                200, json={"models": [{"name": "models/one"}], "nextPageToken": "https://evil.invalid/"}
            )
        assert req.url.params["pageToken"] == "https://evil.invalid/"
        return httpx.Response(200, json={"models": [{"name": "models/two"}]})

    endpoint = (
        "wss://fixture.invalid/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
    )
    assert fetch(handler, endpoint, "gemini_live") == ["one", "two"]
    assert len(calls) == 2


@pytest.mark.parametrize(
    "status,err",
    [
        (301, "redirect"),
        (307, "redirect"),
        (401, "401"),
        (403, "403"),
        (404, "404"),
        (405, "405"),
        (429, "429"),
        (500, "provider"),
        (200, "format"),
    ],
)
def test_http_failure_or_redirect_does_not_expose_body(status, err):
    handler = Mock(
        return_value=httpx.Response(
            status, text="fixture-secret", headers={"Location": "https://elsewhere.invalid/"}
        )
    )
    with pytest.raises(catalog.CatalogError) as exc:
        fetch(handler)
    assert str(exc.value) == err and handler.call_count == 1


def test_deadline_and_input_limits(monkeypatch):
    async def hanging(req):
        await asyncio.Event().wait()

    with pytest.raises(catalog.CatalogError, match="empty"):
        fetch(lambda req: httpx.Response(200, json={"data": []}))
    with pytest.raises(catalog.CatalogError, match="provider"):
        fetch(lambda req: httpx.Response(200, json={"error": "fixture-secret"}))
    monkeypatch.setattr(catalog, "MAX_BYTES", 7)
    with pytest.raises(catalog.CatalogError, match="large"):
        fetch(lambda req: httpx.Response(200, content=b"x" * 8))
    monkeypatch.setattr(catalog, "DEADLINE", 0.03)
    with pytest.raises(catalog.CatalogError, match="timeout"):
        fetch(hanging)
