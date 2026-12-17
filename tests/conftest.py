"""Shared fixtures: an in-process fake of the PinMoat Places API.

The fake mirrors the parts of the real API the MCP server uses: suggest with
strict-then-relaxed matching, nearby with haversine distances and category
filters, the niche aliases of /categories and /cities/suggest.
"""

from __future__ import annotations

import math
import re
from typing import Any

import httpx
import pytest

from pinmoat_mcp.client import PinMoatClient

TOKEN = "test-token"

PLUMBER = ("63be6904847c3692a84b9b5f", "Plumber", "Business and Professional Services > Home Improvement Service > Plumber")
DENTIST = ("4bf58dd8d48988d178941735", "Dentist", "Health and Medicine > Dentist")
SPA = ("4bf58dd8d48988d1ed941735", "Spa", "Business and Professional Services > Health and Beauty Service > Spa")
COFFEE = ("4bf58dd8d48988d1e0931735", "Coffee Shop", "Dining and Drinking > Cafe, Coffee, and Tea House > Coffee Shop")

NICHES = [
    {"alias": "plumbing", "label": "Plumbers"},
    {"alias": "dental", "label": "Dental offices"},
    {"alias": "medspa", "label": "Med spas"},
    {"alias": "homeservices", "label": "Home services"},
]
NICHE_CATEGORY_IDS = {
    "plumbing": [PLUMBER[0]],
    "dental": [DENTIST[0]],
    "medspa": [SPA[0]],
    "homeservices": [],
}

ROOTS = [
    {"id": "4d4b7105d754a06375d81259", "name": "Business and Professional Services", "path": "Business and Professional Services", "level": 1, "parent_id": None},
    {"id": "63be6904847c3692a84b9bb9", "name": "Health and Medicine", "path": "Health and Medicine", "level": 1, "parent_id": None},
]


def _place(
    place_id: str,
    name: str,
    lat: float | None,
    lon: float | None,
    *,
    address: str = "1 Main St",
    locality: str = "Austin",
    region: str = "TX",
    postcode: str = "78701",
    category: tuple[str, str, str] | None = None,
    website: str | None = None,
    tel: str | None = None,
) -> dict[str, Any]:
    categories = (
        [{"id": category[0], "name": category[1], "path": category[2]}] if category else []
    )
    return {
        "fsq_place_id": place_id,
        "name": name,
        "address": address,
        "locality": locality,
        "region": region,
        "postcode": postcode,
        "tel": tel,
        "website": website,
        "latitude": lat,
        "longitude": lon,
        "categories": categories,
        "date_created": "2020-01-01",
        "date_refreshed": "2026-10-01",
        "date_closed": None,
        "is_closed": False,
        "is_flagged": False,
        "is_centroid": False,
        "distance_km": None,
    }


def _build_places() -> list[dict[str, Any]]:
    return [
        _place(
            "a" * 24,
            "Acme Plumbing",
            30.2672,
            -97.7431,
            address="100 Congress Ave",
            website="https://acmeplumbing.example",
            tel="+1 512-555-0101",
            category=PLUMBER,
        ),
        _place("b" * 24, "Bob's Plumbing", 30.2710, -97.7460, address="200 Lavaca St", category=PLUMBER),
        _place("c" * 24, "John's Plumbing & Drain", 30.2500, -97.7600, address="300 South Lamar Blvd", postcode="78704", category=PLUMBER),
        _place("d" * 24, "Smile Dental Studio", 30.2680, -97.7420, address="400 San Jacinto Blvd", category=DENTIST),
        _place("e" * 24, "Glow Med Spa", 30.2685, -97.7425, address="500 Brazos St", category=SPA),
        _place("f" * 24, "Acme Plumbing", 29.7604, -95.3698, address="600 Main St", locality="Houston", postcode="77002", category=PLUMBER),
        _place("1" * 24, "Mystery Co", 30.3000, -97.7000, address="700 Airport Blvd", category=None),
        _place("2" * 24, "Starbucks", 30.2800, -97.7500, address="800 Guadalupe St", category=COFFEE),
        _place("3" * 24, "Starbucks", 47.6062, -122.3321, address="900 Pike St", locality="Seattle", region="WA", postcode="98101", category=COFFEE),
        _place("4" * 24, "Ozark Plumbing", 37.2090, -93.2923, address="10 Park Central Sq", locality="Springfield", region="MO", postcode="65806", category=PLUMBER),
    ]


CITIES = [
    {"city": "Austin", "region": "TX", "open_places": 50},
    {"city": "Houston", "region": "TX", "open_places": 40},
    {"city": "Springfield", "region": "IL", "open_places": 10},
    {"city": "Springfield", "region": "MO", "open_places": 5},
]


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _searchable(place: dict[str, Any]) -> set[str]:
    parts = [
        place.get("name") or "",
        place.get("address") or "",
        place.get("locality") or "",
        place.get("region") or "",
        place.get("postcode") or "",
    ]
    parts += [c.get("name", "") for c in place.get("categories") or []]
    tokens: set[str] = set()
    for part in parts:
        tokens.update(_tokens(part))
    return tokens


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def _category_ids(category: str | None) -> set[str] | None:
    if not category:
        return None
    if len(category) == 24 and all(ch in "0123456789abcdefABCDEF" for ch in category):
        return {category}
    ids = NICHE_CATEGORY_IDS.get(category)
    if ids is None:
        raise ValueError(category)
    return set(ids)


def _place_matches_category(place: dict[str, Any], category: str | None) -> bool:
    ids = _category_ids(category)
    if ids is None:
        return True
    return any(c.get("id") in ids for c in place.get("categories") or [])


class FakePinMoatAPI:
    """Callable httpx.MockTransport handler plus a log of received requests."""

    def __init__(self) -> None:
        self.places = _build_places()
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        params = dict(request.url.params)
        path = request.url.path
        if path == "/api/v1/places/suggest":
            return self._suggest(params)
        if path == "/api/v1/places/nearby":
            return self._nearby(params)
        if path == "/api/v1/categories":
            return self._categories(params)
        if path == "/api/v1/cities/suggest":
            return self._cities(params)
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404, json={"detail": "Not Found"})

    def _suggest(self, params: dict[str, str]) -> httpx.Response:
        q = params.get("q", "")
        category = params.get("category")
        limit = int(params.get("limit", "10"))
        try:
            candidates = [p for p in self.places if _place_matches_category(p, category)]
        except ValueError:
            return httpx.Response(422, json={"detail": f"Unknown category {category}"})
        tokens = _tokens(q)
        strict = [p for p in candidates if set(tokens) <= _searchable(p)]
        relaxed = [p for p in candidates if set(tokens) & _searchable(p)]
        ordered = strict + [p for p in relaxed if p not in strict]
        lat = params.get("lat")
        lon = params.get("lon")
        items = []
        for place in ordered[:limit]:
            item = dict(place)
            if lat is not None and lon is not None and place["latitude"] is not None:
                item["distance_km"] = round(
                    _haversine_km(float(lat), float(lon), place["latitude"], place["longitude"]), 3
                )
            items.append(item)
        return httpx.Response(
            200,
            json={
                "query": q,
                "geo_source": "coordinates" if lat is not None else "none",
                "items": items,
                "fallback": None,
            },
        )

    def _nearby(self, params: dict[str, str]) -> httpx.Response:
        lat = float(params["lat"])
        lon = float(params["lon"])
        radius_m = float(params.get("radius_m", "3000"))
        category = params.get("category")
        limit = int(params.get("limit", "20"))
        try:
            candidates = [
                p
                for p in self.places
                if _place_matches_category(p, category)
                and p["latitude"] is not None
                and p["longitude"] is not None
            ]
        except ValueError:
            return httpx.Response(422, json={"detail": f"Unknown category {category}"})
        found = []
        for place in candidates:
            distance_m = _haversine_km(lat, lon, place["latitude"], place["longitude"]) * 1000
            if distance_m <= radius_m:
                item = dict(place)
                item["distance_km"] = round(distance_m / 1000, 3)
                found.append((distance_m, item))
        found.sort(key=lambda pair: pair[0])
        return httpx.Response(
            200,
            json={
                "latitude": lat,
                "longitude": lon,
                "radius_m": radius_m,
                "items": [item for _, item in found[:limit]],
            },
        )

    def _categories(self, params: dict[str, str]) -> httpx.Response:
        needle = (params.get("q") or "").lower()
        niches = [n for n in NICHES if not needle or needle in n["label"].lower() or needle in n["alias"]]
        categories = [c for c in ROOTS if not needle or needle in c["name"].lower()]
        return httpx.Response(
            200,
            json={
                "parent_id": None,
                "categories": categories if not params.get("parent_id") else [],
                "niches": niches,
            },
        )

    def _cities(self, params: dict[str, str]) -> httpx.Response:
        q = (params.get("q") or "").lower()
        region = (params.get("region") or "").upper()
        limit = int(params.get("limit", "10"))
        items = [
            c
            for c in CITIES
            if c["city"].lower().startswith(q) and (not region or c["region"] == region)
        ]
        return httpx.Response(200, json={"query": q, "items": items[:limit]})


@pytest.fixture
def api() -> FakePinMoatAPI:
    return FakePinMoatAPI()


@pytest.fixture
def client(api: FakePinMoatAPI) -> PinMoatClient:
    return PinMoatClient(
        base_url="https://api.test",
        token=TOKEN,
        transport=httpx.MockTransport(api),
    )
