import json
import os
import pytest
from unittest.mock import AsyncMock, patch

from services.overpass_scraper import build_overpass_query, _parse_element
from services.open_sources import (
    geocode_photon,
    search_photon,
    search_nominatim_poi,
    search_wikidata_poi,
)
from services.geoapify_places import geocode_geoapify, search_geoapify
from services.google_maps_re import (
    parse_directory_card,
    parse_ddg_directory_html,
    search_directory_re,
)
from services.source_manager import geocode_location, discover_leads
from services.lead_filter import filter_leads, is_junk_lead
from services.deduplicator import deduplicate, is_duplicate
from services.stage1_2_enricher import run_stage1_and_stage2


class TestOverpassUpgrades:
    def test_new_category_mapping(self):
        q = build_overpass_query("bakery", 18.52, 73.85)
        assert '"shop"="bakery"' in q

    def test_unknown_category_uses_multi_tag_and_name_fallback(self):
        q = build_overpass_query("pet grooming", 18.52, 73.85)
        assert '"shop"="pet grooming"' in q
        assert '"name"~"pet grooming",i' in q

    def test_parse_element_extracts_rich_osm_tags(self):
        el = {
            "type": "node",
            "id": 12345,
            "lat": 18.5204,
            "lon": 73.8567,
            "tags": {
                "name": "Brew & Bean",
                "amenity": "cafe",
                "contact:phone": "+91 98765 43210;+91 98765 00000",
                "contact:email": "HELLO@BREWANDBEAN.IN",
                "contact:website": "brewandbean.in",
                "contact:instagram": "@brewandbean",
                "addr:street": "FC Road",
                "addr:city": "Pune",
            },
        }
        lead = _parse_element(el)
        assert lead is not None
        assert lead["phone"] == "+919876543210"
        assert lead["email"] == "hello@brewandbean.in"
        assert lead["website"] == "https://brewandbean.in"
        assert "brewandbean" in lead["social_media"]
        assert lead["city"] == "Pune"
        assert lead["osm_id"] == "node/12345"


class TestOpenSources:
    @pytest.mark.asyncio
    async def test_geocode_photon_swaps_lon_lat(self):
        fake_geojson = {
            "features": [
                {"geometry": {"coordinates": [73.8567, 18.5204]}}
            ]
        }
        with patch("services.open_sources.safe_get", new_callable=AsyncMock, return_value=fake_geojson):
            coords = await geocode_photon("Pune")
        assert coords == (18.5204, 73.8567)

    @pytest.mark.asyncio
    async def test_search_photon_filters_boundaries_and_parses_poi(self):
        fake_geojson = {
            "features": [
                {
                    "geometry": {"coordinates": [73.857, 18.521]},
                    "properties": {
                        "name": "Pune",
                        "osm_key": "place",
                        "osm_value": "city",
                    },
                },
                {
                    "geometry": {"coordinates": [73.857, 18.521]},
                    "properties": {
                        "name": "Third Wave Local",
                        "osm_key": "amenity",
                        "osm_value": "cafe",
                        "street": "JM Road",
                        "city": "Pune",
                    },
                },
            ]
        }
        with patch("services.open_sources.safe_get", new_callable=AsyncMock, return_value=fake_geojson):
            leads = await search_photon("cafe", "Pune", 18.5204, 73.8567, 5000)
        assert len(leads) == 1
        assert leads[0]["name"] == "Third Wave Local"
        assert leads[0]["source"] == "photon"

    @pytest.mark.asyncio
    async def test_search_nominatim_poi_extracts_extratags(self):
        fake_nom = [
            {
                "name": "Artisan Roasters",
                "display_name": "Artisan Roasters, Koregaon Park, Pune",
                "category": "amenity",
                "type": "cafe",
                "lat": "18.5362",
                "lon": "73.8940",
                "address": {"city": "Pune"},
                "extratags": {
                    "contact:phone": "+91 98220 11223",
                    "website": "artisanroasters.in",
                    "contact:email": "hi@artisanroasters.in",
                    "opening_hours": "Mo-Su 08:00-22:00",
                },
            }
        ]
        with (
            patch("services.open_sources.asyncio.sleep", new_callable=AsyncMock),
            patch("services.open_sources.safe_get", new_callable=AsyncMock, return_value=fake_nom),
        ):
            leads = await search_nominatim_poi("cafe", "Pune", 18.52, 73.85)
        assert len(leads) == 1
        assert leads[0]["phone"] == "+919822011223"
        assert leads[0]["website"] == "https://artisanroasters.in"
        assert leads[0]["email"] == "hi@artisanroasters.in"

    @pytest.mark.asyncio
    async def test_search_wikidata_poi_parses_sparql(self):
        fake_sparql = {
            "results": {
                "bindings": [
                    {
                        "itemLabel": {"value": "Deccan Gymkhana Club"},
                        "website": {"value": "https://deccangymkhana.com"},
                        "phone": {"value": "+912025678900"},
                        "coord": {"value": "Point(73.8415 18.5158)"},
                    }
                ]
            }
        }
        with patch("services.open_sources.safe_get", new_callable=AsyncMock, return_value=fake_sparql):
            leads = await search_wikidata_poi("gym", 18.52, 73.85)
        assert len(leads) == 1
        assert leads[0]["source"] == "wikidata"
        assert leads[0]["lat"] == pytest.approx(18.5158)


class TestDirectoryRE:
    def test_parse_directory_card_extracts_rating_reviews_phone(self):
        card = parse_directory_card(
            title="IronForge Fitness - Justdial",
            snippet="Rated 4.7/5 based on 312 reviews. Call +91 98765-43210 for membership.",
            url="https://www.justdial.com/Pune/IronForge",
            location_str="Pune",
            business_type="gym",
        )
        assert card is not None
        assert card["name"] == "IronForge Fitness"
        assert card["rating"] == 4.7
        assert card["review_count"] == 312
        assert card["phone"] == "+919876543210"
        assert card["website"] == ""  # Aggregator URL excluded

    def test_parse_directory_card_drops_listicle(self):
        card = parse_directory_card(
            title="Top 10 Best Gyms in Pune - Justdial",
            snippet="Explore top gyms...",
            url="https://justdial.com/list",
        )
        assert card is None

    def test_parse_ddg_html_and_challenge_abort(self):
        html = """
        <div class="result">
            <a class="result__a" href="https://kothrudfitness.in">Kothrud Fitness Studio | Sulekha</a>
            <div class="result__snippet">4.5 ★ (85 reviews) Contact 9823012345</div>
        </div>
        """
        cards = parse_ddg_directory_html(html, "Pune", "gym")
        assert len(cards) == 1
        assert cards[0]["name"] == "Kothrud Fitness Studio"
        assert cards[0]["website"] == "https://kothrudfitness.in"
        assert cards[0]["review_count"] == 85

    @pytest.mark.asyncio
    async def test_search_directory_re_stops_on_captcha(self):
        with patch(
            "services.google_maps_re.safe_get",
            new_callable=AsyncMock,
            return_value="<html>Please solve captcha</html>",
        ):
            res = await search_directory_re("cafe", "Pune")
        assert res == []


class TestStage1AndStage2Integration:
    @pytest.mark.asyncio
    async def test_geocode_location_falls_back_to_photon(self):
        with (
            patch("services.source_manager.asyncio.sleep", new_callable=AsyncMock),
            patch("services.source_manager.safe_get", new_callable=AsyncMock, return_value="[]"),
            patch("services.source_manager.geocode_photon", new_callable=AsyncMock, return_value=(18.52, 73.85)),
        ):
            lat, lon = await geocode_location("Pune")
        assert (lat, lon) == (18.52, 73.85)

    @pytest.mark.asyncio
    async def test_discover_leads_free_only_skips_paid_apis(self):
        osm_sample = [
            {
                "name": "Local Bean", "address": "MG Road", "phone": "9876543210",
                "website": "", "email": "", "has_website": False, "rating": 0.0,
                "review_count": 0, "types": "cafe", "opening_hours": "",
                "lat": 18.52, "lon": 73.85, "source": "osm",
            }
        ]
        with (
            patch("services.source_manager.geocode_location", new_callable=AsyncMock, return_value=(18.52, 73.85)),
            patch("services.source_manager.search_overpass", new_callable=AsyncMock, return_value=osm_sample),
            patch("services.source_manager.search_geoapify", new_callable=AsyncMock, return_value=[]),
            patch("services.source_manager.search_photon", new_callable=AsyncMock, return_value=[]),
            patch("services.source_manager.search_nominatim_poi", new_callable=AsyncMock, return_value=[]),
            patch("services.source_manager.search_directory_re", new_callable=AsyncMock, return_value=[]),
            patch("services.source_manager.search_wikidata_poi", new_callable=AsyncMock, return_value=[]),
            patch("services.source_manager.search_google_places", new_callable=AsyncMock) as mock_gmaps,
        ):
            res = await discover_leads("cafe", "Pune", free_only=True)
        mock_gmaps.assert_not_called()
        assert len(res) == 1
        assert res[0]["phone"] == "+919876543210"

    def test_stage2_filter_and_domain_dedup(self):
        raw = [
            {"name": "COEP Hostel Mess", "address": "Pune", "source": "osm"},
            {"name": "Starbucks Coffee", "address": "FC Road", "source": "osm"},
            {"name": "Zen Brew Cafe", "website": "https://www.zenbrew.in/home", "phone": "", "source": "osm", "lat": 18.52, "lon": 73.85},
            {"name": "Zen Brew", "website": "http://zenbrew.in/", "phone": "+919811122233", "rating": 4.6, "review_count": 120, "source": "directory_re", "lat": 0.0, "lon": 0.0},
        ]
        valid, dropped = filter_leads(raw)
        assert len(dropped) == 2
        deduped = deduplicate(valid)
        assert len(deduped) == 1
        assert deduped[0]["phone"] == "+919811122233"
        assert deduped[0]["rating"] == 4.6
        assert "osm" in deduped[0]["merged_sources"]
        assert "directory_re" in deduped[0]["merged_sources"]

    @pytest.mark.asyncio
    async def test_run_stage1_and_stage2_pipeline(self, tmp_path):
        discovered = [
            {
                "name": "Pulse Gym",
                "address": "Baner, Pune",
                "phone": "9876501234",
                "website": "https://pulsegym.in",
                "email": "",
                "has_website": True,
                "rating": 0.0,
                "review_count": 0,
                "types": "gym",
                "lat": 18.55,
                "lon": 73.78,
                "source": "osm",
            },
            {
                "name": "Gold's Gym Baner",
                "address": "Baner",
                "phone": "9876500000",
                "website": "",
                "email": "",
                "has_website": False,
                "source": "osm",
            },
        ]
        fake_web = {
            "emails": ["info@pulsegym.in"],
            "phones_from_web": [],
            "social": {"instagram": "pulsegym_pune"},
            "is_live": True,
            "tech_hints": ["wordpress"],
            "has_contact_form": True,
        }
        with (
            patch("services.stage1_2_enricher.discover_leads", new_callable=AsyncMock, return_value=discovered),
            patch("services.stage1_2_enricher.scrape_website", new_callable=AsyncMock, return_value=fake_web),
        ):
            res = await run_stage1_and_stage2(
                "gym", "Pune", radius_km=5, save_output=True, output_dir=str(tmp_path)
            )
        assert res["stats"]["discovered_raw"] == 2
        assert res["stats"]["dropped_junk"] == 1
        assert res["stats"]["after_filter_dedup"] == 1
        assert res["stats"]["ready"] == 1
        assert res["leads"][0]["email"] == "info@pulsegym.in"
        assert res["leads"][0]["phone"] == "+919876501234"
        assert os.path.exists(res["csv_path"])
        assert os.path.exists(res["json_path"])


class TestGeoapifyPlaces:
    @pytest.mark.asyncio
    async def test_geocode_geoapify_returns_coords(self):
        fake_resp = {
            "features": [
                {"properties": {"lat": 18.5213, "lon": 73.8545}}
            ]
        }
        with (
            patch("services.geoapify_places.quota.has_quota", return_value=True),
            patch("services.geoapify_places.quota.consume"),
            patch("services.geoapify_places.safe_get", new_callable=AsyncMock, return_value=fake_resp),
        ):
            coords = await geocode_geoapify("Pune", api_key="test_key")
        assert coords == (18.5213, 73.8545)

    @pytest.mark.asyncio
    async def test_search_geoapify_parses_contact_and_raw_osm(self):
        fake_places = {
            "features": [
                {
                    "properties": {
                        "name": "Neha Cafe",
                        "formatted": "Sahakar Nagar, Pune",
                        "city": "Pune",
                        "lat": 18.4892,
                        "lon": 73.8484,
                        "categories": ["catering", "catering.cafe"],
                        "contact": {"phone": 9547516565},
                        "opening_hours": "Mo-Su 09:00-21:00",
                        "datasource": {
                            "raw": {
                                "website": "nehacafe.in",
                                "contact:email": "HI@NEHACAFE.IN",
                                "contact:instagram": "nehacafe_pune",
                            }
                        },
                    }
                }
            ]
        }
        with (
            patch("services.geoapify_places.quota.has_quota", return_value=True),
            patch("services.geoapify_places.quota.consume"),
            patch("services.geoapify_places.safe_get", new_callable=AsyncMock, return_value=fake_places),
        ):
            leads = await search_geoapify("cafe", "Pune", lat=18.52, lon=73.85, api_key="test_key")
        assert len(leads) == 1
        assert leads[0]["name"] == "Neha Cafe"
        assert leads[0]["phone"] == "9547516565"
        assert leads[0]["website"] == "https://nehacafe.in"
        assert leads[0]["email"] == "hi@nehacafe.in"
        assert "nehacafe_pune" in leads[0]["social_media"]
        assert leads[0]["source"] == "geoapify"

