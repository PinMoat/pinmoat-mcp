"""Async HTTP client for the PinMoat Places API.

Only the public endpoints are used (``suggest``, ``nearby``, ``categories``,
``cities/suggest``); the admin lead-generation API is never touched.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from . import __version__

DEFAULT_BASE_URL = "https://api.pinmoat.com"
DEFAULT_TIMEOUT = 15.0
USER_AGENT = f"pinmoat-mcp/{__version__} (+https://github.com/PinMoat/pinmoat-mcp)"


class PinMoatError(Exception):
    """A failure the user or the agent can act on."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class PinMoatInputError(PinMoatError):
    """Invalid tool input: wrong range, unknown category, unknown state."""


class PinMoatAuthError(PinMoatError):
    """The API rejected the token (or none was given)."""


class PinMoatRateLimitError(PinMoatError):
    """HTTP 429 from the API."""

    def __init__(self, message: str, *, retry_after: str | None = None):
        super().__init__(message, status_code=429)
        self.retry_after = retry_after


class PinMoatAPIError(PinMoatError):
    """Any other non-2xx response or a malformed body."""


class PinMoatClient:
    """Thin wrapper around the public PinMoat Places API endpoints."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        token: str | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self._timeout = timeout
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
        )

    @classmethod
    def from_env(cls) -> "PinMoatClient":
        """Build a client from ``PINMOAT_API_BASE``, ``PINMOAT_API_TOKEN``, ``PINMOAT_TIMEOUT``."""
        raw_timeout = os.environ.get("PINMOAT_TIMEOUT", "")
        try:
            timeout = float(raw_timeout) if raw_timeout else DEFAULT_TIMEOUT
        except ValueError:
            raise PinMoatInputError(f"PINMOAT_TIMEOUT must be a number of seconds, got {raw_timeout!r}") from None
        return cls(
            base_url=os.environ.get("PINMOAT_API_BASE", DEFAULT_BASE_URL),
            token=os.environ.get("PINMOAT_API_TOKEN") or None,
            timeout=timeout,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        query = {key: value for key, value in (params or {}).items() if value is not None}
        try:
            response = await self._http.get(path, params=query)
        except httpx.TimeoutException:
            raise PinMoatError(f"PinMoat API did not answer within {self._timeout:g}s") from None
        except httpx.HTTPError as error:
            raise PinMoatError(f"Could not reach the PinMoat API at {self.base_url}: {error}") from None

        if response.status_code == 401:
            raise PinMoatAuthError(
                "PinMoat API rejected the request: missing or invalid API token. "
                "Set PINMOAT_API_TOKEN to a valid key (request a free one at hello@pinmoat.com).",
                status_code=401,
            )
        if response.status_code == 429:
            retry_after = response.headers.get("retry-after")
            wait = f" Retry after {retry_after}s." if retry_after else ""
            raise PinMoatRateLimitError(f"PinMoat API rate limit exceeded.{wait}", retry_after=retry_after)
        if response.status_code >= 400:
            detail = _error_detail(response)
            raise PinMoatAPIError(
                f"PinMoat API returned HTTP {response.status_code}: {detail}",
                status_code=response.status_code,
            )
        try:
            payload = response.json()
        except ValueError:
            raise PinMoatAPIError("PinMoat API returned a non-JSON response") from None
        if not isinstance(payload, dict):
            raise PinMoatAPIError("PinMoat API returned an unexpected JSON payload")
        return payload

    async def health(self) -> dict[str, Any]:
        return await self._get("/health")

    async def suggest(
        self,
        q: str,
        *,
        lat: float | None = None,
        lon: float | None = None,
        radius_km: float | None = None,
        category: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        return await self._get(
            "/api/v1/places/suggest",
            {
                "q": q,
                "lat": lat,
                "lon": lon,
                "radius_km": radius_km,
                "category": category,
                "limit": limit,
            },
        )

    async def nearby(
        self,
        lat: float,
        lon: float,
        *,
        radius_m: int = 3000,
        category: str | None = None,
        has_website: bool | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        return await self._get(
            "/api/v1/places/nearby",
            {
                "lat": lat,
                "lon": lon,
                "radius_m": radius_m,
                "category": category,
                "has_website": has_website,
                "limit": limit,
            },
        )

    async def categories(self, *, q: str | None = None, parent_id: str | None = None) -> dict[str, Any]:
        return await self._get("/api/v1/categories", {"q": q, "parent_id": parent_id})

    async def cities_suggest(
        self, q: str, *, region: str | None = None, limit: int = 10
    ) -> dict[str, Any]:
        return await self._get(
            "/api/v1/cities/suggest",
            {"q": q, "region": region, "limit": limit},
        )


def _error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text[:200] or response.reason_phrase or "unknown error"
    if isinstance(payload, dict) and "detail" in payload:
        detail = payload["detail"]
        return detail if isinstance(detail, str) else str(detail)
    return str(payload)[:200]
