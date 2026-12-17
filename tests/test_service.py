"""Tests for the tool logic against the in-process fake API."""

from __future__ import annotations

import pytest

from pinmoat_mcp import service
from pinmoat_mcp.client import PinMoatError, PinMoatInputError

from conftest import PLUMBER, FakePinMoatAPI


async def test_find_competitors_locates_business_and_lists_same_category_neighbours(client):
    result = await service.find_competitors(
        client, business_name="Acme Plumbing", city="Austin", state="TX"
    )
    target = result["target"]
    assert target["name"] == "Acme Plumbing"
    assert target["address"] == "100 Congress Ave, Austin, TX 78701"
    assert target["latitude"] == 30.2672 and target["longitude"] == -97.7431
    assert target["website"] == "https://acmeplumbing.example"

    names = [c["name"] for c in result["competitors"]]
    assert names == ["Bob's Plumbing", "John's Plumbing & Drain"]
    assert all(c["fsq_place_id"] != target["fsq_place_id"] for c in result["competitors"])
    distances = [c["distance_km"] for c in result["competitors"]]
    assert distances == sorted(distances) and distances[0] < 1.0
    assert "Smile Dental Studio" not in names
    assert result["search"] == {
        "category": PLUMBER[0],
        "radius_m": 3000,
        "returned": 2,
    }
    assert result["attribution"].startswith("Contains data from Foursquare")


async def test_find_competitors_normalizes_state_name_and_disambiguates_city(client, api: FakePinMoatAPI):
    result = await service.find_competitors(
        client, business_name="Acme Plumbing", city="Austin", state="Texas"
    )
    suggest_requests = [r for r in api.requests if r.url.path.endswith("/suggest")]
    assert suggest_requests[0].url.params["q"] == "Acme Plumbing Austin TX"
    assert result["target"]["address"].endswith("Austin, TX 78701")


async def test_find_competitors_resolves_trade_synonym_to_niche_alias(client):
    result = await service.find_competitors(
        client, business_name="Acme Plumbing", city="Austin", state="TX", category="plumber"
    )
    assert result["search"]["category"] == "plumbing"
    assert [c["name"] for c in result["competitors"]] == ["Bob's Plumbing", "John's Plumbing & Drain"]


async def test_find_competitors_uses_explicit_category_when_target_has_none(client):
    result = await service.find_competitors(
        client,
        business_name="Mystery Co",
        city="Austin",
        state="TX",
        category="plumber",
        radius_m=6000,
    )
    assert result["target"]["name"] == "Mystery Co"
    assert result["search"]["category"] == "plumbing"
    assert {c["name"] for c in result["competitors"]} == {"Acme Plumbing", "Bob's Plumbing"}


async def test_find_competitors_without_category_and_target_has_none_explains(client):
    result = await service.find_competitors(
        client, business_name="Mystery Co", city="Austin", state="TX"
    )
    assert result["competitors"] == []
    assert "no category" in result["note"].lower()


async def test_find_competitors_not_found_raises_helpful_error(client):
    with pytest.raises(PinMoatError, match="No US business matching"):
        await service.find_competitors(
            client, business_name="Nonexistent Widgets LLC", city="Austin", state="TX"
        )


async def test_find_competitors_validates_arguments(client):
    with pytest.raises(PinMoatInputError, match="business_name"):
        await service.find_competitors(client, business_name="A")
    with pytest.raises(PinMoatInputError, match="radius_m"):
        await service.find_competitors(client, business_name="Acme Plumbing", radius_m=0)
    with pytest.raises(PinMoatInputError, match="limit"):
        await service.find_competitors(client, business_name="Acme Plumbing", limit=21)
    with pytest.raises(PinMoatInputError, match="Unknown US state"):
        await service.find_competitors(client, business_name="Acme Plumbing", state="Atlantis")


async def test_nearby_competitors_filters_by_category_and_reports_distance(client):
    result = await service.nearby_competitors(
        client, lat=30.2672, lon=-97.7431, category="plumber", radius_m=3000
    )
    names = [c["name"] for c in result["competitors"]]
    assert names == ["Acme Plumbing", "Bob's Plumbing", "John's Plumbing & Drain"]
    assert result["competitors"][0]["distance_km"] < 0.01
    assert result["search"] == {"category": "plumbing", "radius_m": 3000, "returned": 3}


async def test_nearby_competitors_without_category_warns(client):
    result = await service.nearby_competitors(client, lat=30.2672, lon=-97.7431, radius_m=1000)
    assert result["search"]["category"] is None
    assert "No category filter" in result["note"]
    assert len(result["competitors"]) > 0


async def test_nearby_competitors_rejects_unknown_category_and_bad_coordinates(client):
    with pytest.raises(PinMoatInputError, match="Unknown category") as excinfo:
        await service.nearby_competitors(client, lat=30.0, lon=-97.0, category="spaceship")
    assert "plumbing" in str(excinfo.value)
    with pytest.raises(PinMoatInputError, match="lat"):
        await service.nearby_competitors(client, lat=95.0, lon=-97.0)
    with pytest.raises(PinMoatInputError, match="lon"):
        await service.nearby_competitors(client, lat=30.0, lon=-197.0)
    with pytest.raises(PinMoatInputError, match="radius_m"):
        await service.nearby_competitors(client, lat=30.0, lon=-97.0, radius_m=25_001)


async def test_find_competitors_in_city_uses_approximate_center(client):
    result = await service.find_competitors_in_city(
        client, city="Austin", state="Texas", category="plumbing"
    )
    assert result["city"] == {"city": "Austin", "region": "TX"}
    assert {c["name"] for c in result["competitors"]} == {
        "Acme Plumbing",
        "Bob's Plumbing",
        "John's Plumbing & Drain",
    }
    assert 30.2 < result["center"]["latitude"] < 30.3
    assert -97.8 < result["center"]["longitude"] < -97.7
    assert "median" in result["note"].lower()


async def test_find_competitors_in_city_respects_state_for_ambiguous_city(client):
    result = await service.find_competitors_in_city(
        client, city="Springfield", state="MO", category="plumbing"
    )
    assert result["city"] == {"city": "Springfield", "region": "MO"}


async def test_find_competitors_in_city_errors_for_unknown_city(client):
    with pytest.raises(PinMoatError, match="was not found"):
        await service.find_competitors_in_city(client, city="Atlantis", state="TX", category="plumbing")


async def test_find_competitors_in_city_asks_for_state_when_city_is_ambiguous(client):
    with pytest.raises(PinMoatError, match="ambiguous") as excinfo:
        await service.find_competitors_in_city(client, city="Springfield", category="plumbing")
    assert "Springfield, IL" in str(excinfo.value) and "Springfield, MO" in str(excinfo.value)


async def test_category_resolution_is_cached_per_client(client, api: FakePinMoatAPI):
    await service.find_competitors(
        client, business_name="Acme Plumbing", city="Austin", state="TX", category="plumber"
    )
    await service.nearby_competitors(client, lat=30.2672, lon=-97.7431, category="plumber")
    category_requests = [r for r in api.requests if r.url.path.endswith("/categories")]
    assert len(category_requests) == 1


async def test_search_businesses_returns_coordinates_and_distance(client):
    result = await service.search_businesses(
        client, query="Starbucks", city="Austin", state="TX", limit=5
    )
    assert result["query"] == "Starbucks Austin TX"
    assert result["matches"][0]["name"] == "Starbucks"
    assert result["matches"][0]["address"].endswith("Austin, TX 78701")
    assert result["matches"][0]["latitude"] == 30.28 and result["matches"][0]["longitude"] == -97.75
    # loose single-token matches on the city name are filtered out
    assert all("Plumbing" not in m["name"] and "Dental" not in m["name"] for m in result["matches"])

    located = await service.search_businesses(
        client, query="Starbucks", lat=30.28, lon=-97.75, limit=5
    )
    assert located["matches"][0]["distance_km"] == 0.0
    assert located["matches"][0]["address"].endswith("Austin, TX 78701")


def test_name_similarity_accepts_typos_and_suffixes_and_rejects_strangers():
    from pinmoat_mcp.service import NAME_MATCH_THRESHOLD, _name_similarity

    assert _name_similarity("Starbuks", "Starbucks") >= NAME_MATCH_THRESHOLD
    assert _name_similarity("Acme Plumbing", "Acme Plumbing & Heating") >= NAME_MATCH_THRESHOLD
    assert _name_similarity("Nonexistent Widgets LLC", "Acme Plumbing") < NAME_MATCH_THRESHOLD
    assert _name_similarity("Acme Plumbing", None) == 0.0


async def test_search_businesses_validates_arguments(client):
    with pytest.raises(PinMoatInputError, match="query"):
        await service.search_businesses(client, query="x")
    with pytest.raises(PinMoatInputError, match="together"):
        await service.search_businesses(client, query="Starbucks", lat=30.0)
    with pytest.raises(PinMoatInputError, match="limit"):
        await service.search_businesses(client, query="Starbucks", limit=16)


async def test_list_categories_returns_aliases_and_filters(client):
    result = await service.list_categories(client)
    assert {n["alias"] for n in result["niches"]} == {"plumbing", "dental", "medspa", "homeservices"}
    assert "plumbing" in result["hint"]

    filtered = await service.list_categories(client, query="dental")
    assert [n["alias"] for n in filtered["niches"]] == ["dental"]
