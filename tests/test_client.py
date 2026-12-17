"""Tests for the HTTP client: auth header, error mapping, env configuration."""

from __future__ import annotations

import httpx
import pytest

from pinmoat_mcp.client import (
    PinMoatAPIError,
    PinMoatAuthError,
    PinMoatClient,
    PinMoatError,
    PinMoatInputError,
    PinMoatRateLimitError,
)


def _client_with(handler, token="secret"):
    return PinMoatClient(
        base_url="https://api.test/",
        token=token,
        timeout=2.0,
        transport=httpx.MockTransport(handler),
    )


async def test_token_is_sent_as_bearer_and_none_params_are_dropped():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": []})

    client = _client_with(handler)
    await client.suggest("acme", category=None, lat=None, lon=None, limit=3)
    request = seen[0]
    assert request.headers["authorization"] == "Bearer secret"
    assert request.url.params["q"] == "acme"
    assert request.url.params["limit"] == "3"
    assert "category" not in request.url.params
    assert "lat" not in request.url.params
    assert str(request.url).startswith("https://api.test/api/v1/places/suggest")


async def test_missing_token_401_becomes_helpful_auth_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "Missing or invalid API token"})

    client = _client_with(handler, token=None)
    with pytest.raises(PinMoatAuthError, match="PINMOAT_API_TOKEN"):
        await client.nearby(30.0, -97.0)


async def test_rate_limit_429_reports_retry_after():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "7"}, json={"detail": "slow down"})

    client = _client_with(handler)
    with pytest.raises(PinMoatRateLimitError) as excinfo:
        await client.categories()
    assert excinfo.value.retry_after == "7"
    assert "7s" in str(excinfo.value)


async def test_422_detail_is_surfaced():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "Unknown category coffee"})

    client = _client_with(handler)
    with pytest.raises(PinMoatAPIError, match="Unknown category coffee") as excinfo:
        await client.nearby(30.0, -97.0, category="coffee")
    assert excinfo.value.status_code == 422


async def test_timeout_and_network_errors_become_pinmoat_errors():
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(PinMoatError, match="within 2s"):
        await _client_with(timeout).health()
    with pytest.raises(PinMoatError, match="Could not reach"):
        await _client_with(refused).health()


async def test_non_json_body_is_reported():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>oops</html>")

    with pytest.raises(PinMoatAPIError, match="non-JSON"):
        await _client_with(handler).health()


async def test_from_env_reads_base_token_and_timeout(monkeypatch):
    monkeypatch.setenv("PINMOAT_API_BASE", "http://127.0.0.1:9999/")
    monkeypatch.setenv("PINMOAT_API_TOKEN", "env-token")
    monkeypatch.setenv("PINMOAT_TIMEOUT", "4.5")
    client = PinMoatClient.from_env()
    assert client.base_url == "http://127.0.0.1:9999"
    assert client._timeout == 4.5
    await client.aclose()


def test_from_env_rejects_bad_timeout(monkeypatch):
    monkeypatch.setenv("PINMOAT_TIMEOUT", "soon")
    with pytest.raises(PinMoatInputError, match="PINMOAT_TIMEOUT"):
        PinMoatClient.from_env()
