"""Tool logic for the PinMoat Places MCP server.

Kept free of MCP imports so it can be tested directly against an HTTP mock or a
local PinMoat API instance.  Every function returns a compact JSON-serialisable
dict that an LLM can read without wading through raw API payloads.
"""

from __future__ import annotations

import difflib
import re
import statistics
from typing import Any

from .client import PinMoatClient, PinMoatError, PinMoatInputError
from .us_states import normalize_state

ATTRIBUTION = "Contains data from Foursquare Open Source Places (Apache 2.0)"

MAX_RADIUS_M = 25_000
MAX_NEARBY_LIMIT = 20
MAX_SUGGEST_LIMIT = 15

# suggest() falls back to matching a single token when the exact name is absent
# (e.g. "Nonexistent Widgets Austin TX" returns random Austin businesses).  A
# candidate is only accepted as the target when its name is similar enough to
# what the user asked for.
NAME_MATCH_THRESHOLD = 0.55

# Common trade words -> niche aliases understood by the API (see app/places/niches.json).
SYNONYMS: dict[str, str] = {
    "plumber": "plumbing",
    "plumbers": "plumbing",
    "plumbing": "plumbing",
    "pipe repair": "plumbing",
    "dentist": "dental",
    "dentists": "dental",
    "dental": "dental",
    "dental office": "dental",
    "dental clinic": "dental",
    "hvac": "hvac",
    "hvac contractor": "hvac",
    "heating and air": "hvac",
    "air conditioning": "hvac",
    "roofer": "roofing",
    "roofers": "roofing",
    "roofing": "roofing",
    "roofing contractor": "roofing",
    "electrician": "electrical",
    "electricians": "electrical",
    "electrical": "electrical",
    "landscaper": "landscaping",
    "landscapers": "landscaping",
    "landscaping": "landscaping",
    "lawn care": "landscaping",
    "pest control": "pestcontrol",
    "exterminator": "pestcontrol",
    "real estate": "realestate",
    "realtor": "realestate",
    "realtors": "realestate",
    "real estate agent": "realestate",
    "auto repair": "autoservice",
    "mechanic": "autoservice",
    "auto service": "autoservice",
    "car repair": "autoservice",
    "lawyer": "legal",
    "lawyers": "legal",
    "attorney": "legal",
    "attorneys": "legal",
    "legal": "legal",
    "insurance": "insurance",
    "insurance agent": "insurance",
    "accountant": "accounting",
    "accounting": "accounting",
    "bookkeeper": "accounting",
    "financial advisor": "financial",
    "financial services": "financial",
    "med spa": "medspa",
    "medspa": "medspa",
    "medical spa": "medspa",
    "aesthetics": "medspa",
    "beauty": "beauty",
    "beauty salon": "beauty",
    "hair salon": "beauty",
    "nail salon": "beauty",
    "chiropractor": "chiropractic",
    "chiropractors": "chiropractic",
    "chiropractic": "chiropractic",
    "physical therapy": "physicaltherapy",
    "physical therapist": "physicaltherapy",
    "physiotherapist": "physicaltherapy",
    "therapist": "mentalhealth",
    "mental health": "mentalhealth",
    "psychologist": "mentalhealth",
    "counselor": "mentalhealth",
    "veterinarian": "veterinary",
    "veterinarians": "veterinary",
    "vet": "veterinary",
    "veterinary": "veterinary",
    "it": "it",
    "it services": "it",
    "it support": "it",
    "marketing": "marketing",
    "seo": "marketing",
    "marketing agency": "marketing",
    "digital marketing": "marketing",
    "home services": "homeservices",
    "home service": "homeservices",
    "contractor": "homeservices",
    "contractors": "homeservices",
}


class CategoryResolver:
    """Turns a user-supplied category (alias, label, synonym or id) into an API category."""

    def __init__(self, client: PinMoatClient):
        self._client = client
        self._labels: dict[str, str] | None = None
        self._aliases: list[str] = []

    async def _load(self) -> None:
        if self._labels is not None:
            return
        payload = await self._client.categories()
        niches = payload.get("niches") or []
        labels: dict[str, str] = {}
        aliases: list[str] = []
        for niche in niches:
            alias = niche.get("alias")
            label = niche.get("label")
            if not alias:
                continue
            aliases.append(alias)
            labels[alias.lower()] = alias
            if label:
                labels[" ".join(label.lower().split())] = alias
        self._labels = labels
        self._aliases = aliases

    async def resolve(self, value: str | None) -> str | None:
        if value is None:
            return None
        raw = value.strip()
        if not raw:
            return None
        if _is_category_id(raw):
            return raw
        await self._load()
        assert self._labels is not None
        key = " ".join(raw.lower().split())
        if key in self._labels:
            return self._labels[key]
        synonym = SYNONYMS.get(key)
        if synonym and synonym in self._aliases:
            return synonym
        if key.endswith("s"):
            synonym = SYNONYMS.get(key[:-1])
            if synonym and synonym in self._aliases:
                return synonym
        hint = (
            f"Pass a niche alias such as {', '.join(sorted(self._aliases))}, or call list_categories() to see them all."
            if self._aliases
            else "Call list_categories() to see the available aliases."
        )
        raise PinMoatInputError(f"Unknown category {value!r}. {hint}")


def _resolver(client: PinMoatClient) -> CategoryResolver:
    """One resolver per client, so /categories is fetched at most once per session."""
    resolver = getattr(client, "_pinmoat_category_resolver", None)
    if resolver is None:
        resolver = CategoryResolver(client)
        client._pinmoat_category_resolver = resolver  # type: ignore[attr-defined]
    return resolver


def _is_category_id(value: str) -> bool:
    return len(value) == 24 and all(char in "0123456789abcdefABCDEF" for char in value)


def _validate_radius(value: float) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PinMoatInputError("radius_m must be a number of metres")
    if not 1 <= value <= MAX_RADIUS_M:
        raise PinMoatInputError(f"radius_m must be between 1 and {MAX_RADIUS_M}")
    return int(round(value))


def _validate_limit(value: int, maximum: int = MAX_NEARBY_LIMIT) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PinMoatInputError("limit must be an integer")
    if not 1 <= value <= maximum:
        raise PinMoatInputError(f"limit must be between 1 and {maximum}")
    return value


def _validate_point(lat: float, lon: float) -> tuple[float, float]:
    if isinstance(lat, bool) or isinstance(lon, bool) or not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        raise PinMoatInputError("lat and lon must be numbers")
    if not -90 <= lat <= 90:
        raise PinMoatInputError("lat must be between -90 and 90")
    if not -180 <= lon <= 180:
        raise PinMoatInputError("lon must be between -180 and 180")
    return float(lat), float(lon)


def _full_address(place: dict[str, Any]) -> str | None:
    parts = [
        place.get("address"),
        place.get("locality"),
        " ".join(p for p in (place.get("region"), place.get("postcode")) if p) or None,
    ]
    text = ", ".join(str(part).strip() for part in parts if part and str(part).strip())
    return text or None


def _category_names(place: dict[str, Any]) -> list[str]:
    return [c["name"] for c in place.get("categories") or [] if c.get("name")]


def _primary_category_id(place: dict[str, Any]) -> str | None:
    categories = place.get("categories") or []
    for category in categories:
        if category.get("id"):
            return category["id"]
    return None


def _place_card(place: dict[str, Any], *, include_coordinates: bool = False) -> dict[str, Any]:
    card: dict[str, Any] = {
        "fsq_place_id": place.get("fsq_place_id"),
        "name": place.get("name"),
        "address": _full_address(place),
        "category": ", ".join(_category_names(place)) or None,
    }
    if place.get("website"):
        card["website"] = place["website"]
    if place.get("tel"):
        card["tel"] = place["tel"]
    if include_coordinates:
        card["latitude"] = place.get("latitude")
        card["longitude"] = place.get("longitude")
    return card


def _competitor_card(place: dict[str, Any]) -> dict[str, Any]:
    card = _place_card(place)
    if place.get("distance_km") is not None:
        card["distance_km"] = round(float(place["distance_km"]), 3)
    return card


def _normalize_name(text: str | None) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _name_similarity(requested: str | None, candidate: str | None) -> float:
    """How close a returned business name is to the requested one (0..1).

    Tolerates typos ("Starbuks" / "Starbucks") and suffixes
    ("Acme Plumbing" / "Acme Plumbing & Heating").
    """
    first = _normalize_name(requested)
    second = _normalize_name(candidate)
    if not first or not second:
        return 0.0
    if first == second:
        return 1.0
    ratio = difflib.SequenceMatcher(None, first, second).ratio()
    if first in second or second in first:
        ratio = max(ratio, 0.85)
    return ratio


def _pick_target(
    items: list[dict[str, Any]],
    business_name: str,
    city: str | None,
    state: str | None,
) -> dict[str, Any] | None:
    """Best match among suggest() hits: similar name, located, in the requested city/state."""
    located = [
        item
        for item in items
        if item.get("latitude") is not None and item.get("longitude") is not None
    ]
    if not located:
        return None

    def score(item: dict[str, Any]) -> float:
        points = _name_similarity(business_name, item.get("name"))
        if city and (item.get("locality") or "").strip().lower() == city.strip().lower():
            points += 0.5
        if state and (item.get("region") or "").strip().upper() == state.upper():
            points += 0.25
        return points

    return max(located, key=score)  # max() keeps the first of equal scores: suggest order wins


async def _locate(
    client: PinMoatClient,
    business_name: str,
    city: str | None,
    state: str | None,
    category: str | None,
) -> list[dict[str, Any]]:
    """Find the target business; retries without the category, then without city/state."""
    query = " ".join(part for part in (business_name, city, state) if part)
    attempts: list[tuple[str, str | None]] = [(query, category)]
    if category is not None:
        attempts.append((query, None))
    if city or state:
        attempts.append((business_name, category))
        if category is not None:
            attempts.append((business_name, None))
    seen: set[tuple[str, str | None]] = set()
    for q, cat in attempts:
        if (q, cat) in seen:
            continue
        seen.add((q, cat))
        payload = await client.suggest(q=q, category=cat, limit=5)
        items = payload.get("items") or []
        relevant = [
            item
            for item in items
            if _name_similarity(business_name, item.get("name")) >= NAME_MATCH_THRESHOLD
        ]
        if relevant:
            return relevant
    return []


async def find_competitors(
    client: PinMoatClient,
    *,
    business_name: str,
    city: str | None = None,
    state: str | None = None,
    radius_m: int = 3000,
    category: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Locate a US business, then return same-category businesses around it."""
    name = (business_name or "").strip()
    if len(name) < 2:
        raise PinMoatInputError("business_name must be at least 2 characters")
    radius_m = _validate_radius(radius_m)
    limit = _validate_limit(limit)
    state_code = _normalize_state_or_raise(state)
    category_key = await _resolver(client).resolve(category)
    city_clean = city.strip() if city and city.strip() else None

    items = await _locate(client, name, city_clean, state_code, category_key)
    if not items:
        where = f" in {city_clean}" + (f", {state_code}" if state_code else "") if city_clean else ""
        raise PinMoatError(
            f"No US business matching {name!r}{where} was found in PinMoat's 24.5M-place database. "
            "Check the spelling, or call search_businesses() to see candidate matches."
        )
    target = _pick_target(items, name, city_clean, state_code)
    if target is None:
        raise PinMoatError(
            f"Found {items[0].get('name')!r}, but it has no coordinates in the data set, "
            "so nearby competitors cannot be searched. Pass explicit lat/lon to nearby_competitors()."
        )

    effective_category = category_key or _primary_category_id(target)
    result: dict[str, Any] = {
        "target": _place_card(target, include_coordinates=True),
        "competitors": [],
        "search": {
            "category": effective_category,
            "radius_m": radius_m,
            "returned": 0,
        },
        "attribution": ATTRIBUTION,
    }
    if effective_category is None:
        result["note"] = (
            "The target business has no category in Foursquare data, so no category filter can be applied. "
            "Pass a category alias (e.g. 'plumbing'; call list_categories() for the full list) to find its competitors."
        )
        return result

    payload = await client.nearby(
        target["latitude"],
        target["longitude"],
        radius_m=radius_m,
        category=effective_category,
        limit=min(limit + 1, MAX_NEARBY_LIMIT),
    )
    competitors = [
        item
        for item in payload.get("items") or []
        if item.get("fsq_place_id") != target.get("fsq_place_id")
    ][:limit]
    result["competitors"] = [_competitor_card(item) for item in competitors]
    result["search"]["returned"] = len(competitors)
    return result


async def nearby_competitors(
    client: PinMoatClient,
    *,
    lat: float,
    lon: float,
    category: str | None = None,
    radius_m: int = 3000,
    limit: int = 10,
) -> dict[str, Any]:
    """List businesses of a category around explicit coordinates."""
    lat, lon = _validate_point(lat, lon)
    radius_m = _validate_radius(radius_m)
    limit = _validate_limit(limit)
    category_key = await _resolver(client).resolve(category)

    payload = await client.nearby(lat, lon, radius_m=radius_m, category=category_key, limit=limit)
    competitors = [_competitor_card(item) for item in payload.get("items") or []]
    result: dict[str, Any] = {
        "center": {"latitude": lat, "longitude": lon},
        "competitors": competitors,
        "search": {"category": category_key, "radius_m": radius_m, "returned": len(competitors)},
        "attribution": ATTRIBUTION,
    }
    if category_key is None:
        result["note"] = (
            "No category filter was applied, so results are all nearby businesses rather than competitors. "
            "Pass a category alias (e.g. 'plumbing'; call list_categories()) to narrow them down."
        )
    return result


async def find_competitors_in_city(
    client: PinMoatClient,
    *,
    city: str,
    state: str | None = None,
    category: str,
    radius_m: int = 8000,
    limit: int = 10,
) -> dict[str, Any]:
    """Find businesses of a category in a US city without naming a target business."""
    city_clean = (city or "").strip()
    if len(city_clean) < 2:
        raise PinMoatInputError("city must be at least 2 characters")
    radius_m = _validate_radius(radius_m)
    limit = _validate_limit(limit)
    state_code = _normalize_state_or_raise(state)
    category_key = await _resolver(client).resolve(category)
    if category_key is None:
        raise PinMoatInputError("category is required, e.g. category='plumbing' (see list_categories())")

    cities_payload = await client.cities_suggest(city_clean, region=state_code, limit=10)
    city_items = cities_payload.get("items") or []
    exact = [
        item
        for item in city_items
        if (item.get("city") or "").strip().lower() == city_clean.lower()
    ]
    if len(exact) == 1:
        chosen = exact[0]
    elif len(exact) > 1:
        options = ", ".join(f"{item.get('city')}, {item.get('region')}" for item in exact[:5])
        raise PinMoatError(
            f"City {city_clean!r} is ambiguous ({options}). Pass state= to choose one."
        )
    elif len(city_items) == 1:
        chosen = city_items[0]
    else:
        chosen = None
    if chosen is None:
        where = f" in {state_code}" if state_code else ""
        raise PinMoatError(
            f"City {city_clean!r}{where} was not found. Check the spelling, or try a larger nearby city."
        )
    canonical_city = chosen.get("city") or city_clean
    region = chosen.get("region")
    query = f"{canonical_city} {region}" if region else canonical_city

    payload = await client.suggest(q=query, category=category_key, limit=MAX_SUGGEST_LIMIT)
    located = [
        item
        for item in payload.get("items") or []
        if item.get("latitude") is not None and item.get("longitude") is not None
    ]
    same_city = [
        item
        for item in located
        if (item.get("locality") or "").strip().lower() == canonical_city.strip().lower()
        and (not region or (item.get("region") or "").strip().upper() == region.upper())
    ]
    if same_city:
        located = same_city
    if not located:
        raise PinMoatError(
            f"No businesses in category {category_key!r} were found in {canonical_city}"
            + (f", {region}" if region else "")
            + ". Try another category alias or a larger radius via nearby_competitors()."
        )

    center_lat = statistics.median(item["latitude"] for item in located)
    center_lon = statistics.median(item["longitude"] for item in located)
    nearby_payload = await client.nearby(
        center_lat, center_lon, radius_m=radius_m, category=category_key, limit=limit
    )
    competitors = [_competitor_card(item) for item in nearby_payload.get("items") or []]
    return {
        "city": {"city": canonical_city, "region": region},
        "center": {"latitude": round(center_lat, 6), "longitude": round(center_lon, 6)},
        "competitors": competitors,
        "search": {"category": category_key, "radius_m": radius_m, "returned": len(competitors)},
        "note": (
            "The search center is the median position of matching businesses in the city "
            "(an approximate city center, not an official geocode)."
        ),
        "attribution": ATTRIBUTION,
    }


async def search_businesses(
    client: PinMoatClient,
    *,
    query: str,
    city: str | None = None,
    state: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    category: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Typo-tolerant business name search with optional location bias."""
    text = (query or "").strip()
    if len(text) < 2:
        raise PinMoatInputError("query must be at least 2 characters")
    limit = _validate_limit(limit, MAX_SUGGEST_LIMIT)
    if (lat is None) != (lon is None):
        raise PinMoatInputError("lat and lon must be given together")
    if lat is not None and lon is not None:
        lat, lon = _validate_point(lat, lon)
    state_code = _normalize_state_or_raise(state)
    category_key = await _resolver(client).resolve(category)
    city_clean = city.strip() if city and city.strip() else None
    full_query = " ".join(part for part in (text, city_clean, state_code) if part)

    payload = await client.suggest(
        q=full_query, lat=lat, lon=lon, category=category_key, limit=limit
    )
    items = payload.get("items") or []
    if not items and category_key is not None:
        payload = await client.suggest(q=full_query, lat=lat, lon=lon, limit=limit)
        items = payload.get("items") or []

    # suggest() may pad short results with loose matches on a single token
    # (e.g. the city); keep only names that actually resemble the query.
    relevant = [
        item
        for item in items
        if _name_similarity(text, item.get("name")) >= NAME_MATCH_THRESHOLD
    ]

    def rank(item: dict[str, Any]) -> float:
        points = _name_similarity(text, item.get("name"))
        if city_clean and (item.get("locality") or "").strip().lower() == city_clean.lower():
            points += 0.5
        if state_code and (item.get("region") or "").strip().upper() == state_code:
            points += 0.25
        if item.get("distance_km") is not None:
            points -= min(float(item["distance_km"]), 1000.0) * 0.001
        return -points

    relevant.sort(key=rank)  # stable: equal scores keep the API order

    matches = []
    for item in relevant:
        card = _place_card(item, include_coordinates=True)
        if item.get("distance_km") is not None:
            card["distance_km"] = round(float(item["distance_km"]), 3)
        matches.append(card)
    return {
        "query": full_query,
        "matches": matches,
        "attribution": ATTRIBUTION,
    }


async def list_categories(client: PinMoatClient, *, query: str | None = None) -> dict[str, Any]:
    """Niche aliases accepted by the ``category`` argument, plus top-level categories."""
    payload = await client.categories(q=(query.strip() if query and query.strip() else None))
    niches = [
        {"alias": niche.get("alias"), "label": niche.get("label")}
        for niche in payload.get("niches") or []
        if niche.get("alias")
    ]
    categories = [
        {"id": category.get("id"), "name": category.get("name"), "path": category.get("path")}
        for category in payload.get("categories") or []
        if category.get("id")
    ]
    return {
        "niches": niches,
        "categories": categories,
        "hint": "Pass a niche alias (e.g. 'plumbing', 'dental', 'medspa') as the category argument.",
        "attribution": ATTRIBUTION,
    }


def _normalize_state_or_raise(state: str | None) -> str | None:
    if state is None or not state.strip():
        return None
    code = normalize_state(state)
    if code is None:
        raise PinMoatInputError(
            f"Unknown US state {state!r}: use a two-letter code such as 'TX', or a full name such as 'Texas'."
        )
    return code
