import asyncio
import json
from utils.rate_limiter import quota
from utils.request_manager import safe_get
from utils.phone_normalizer import normalize_phone
from services.overpass_scraper import search_overpass
from services.open_sources import (
    geocode_photon,
    search_photon,
    search_nominatim_poi,
    search_wikidata_poi,
)
from services.geoapify_places import geocode_geoapify, search_geoapify
from services.google_maps_re import search_directory_re
from services.google_places import search_google_places
from services.foursquare_places import search_foursquare
from services.here_places import search_here
from services.deduplicator import deduplicate

MIN_RESULTS = 15  # Stop waterfall if we already have enough


async def geocode_location(location_str: str) -> tuple[float, float]:
    """Free geocoding: Nominatim (1 req/sec) with automatic Photon fallback (zero key)."""
    await asyncio.sleep(1)
    result = await safe_get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": location_str, "format": "json", "limit": 1},
        is_scrape=True,
    )
    if result and isinstance(result, str):
        try:
            items = json.loads(result)
            if isinstance(items, list) and len(items) > 0:
                return float(items[0]["lat"]), float(items[0]["lon"])
            print(f"  [WARN] Nominatim returned empty for '{location_str}', trying Photon...")
        except Exception as e:
            print(f"    Error parsing Nominatim response: {e}")

    # Fallback 1: Komoot Photon (100% free OSM geocoder, no API key)
    coords = await geocode_photon(location_str)
    if coords:
        return coords

    # Fallback 2: Geoapify Geocoding (free 3,000/day, no credit card)
    coords = await geocode_geoapify(location_str)
    if coords:
        return coords

    raise ValueError(f"Could not geocode location: '{location_str}'")


def _print_source_result(source: str, count: int, remaining: int | None = None) -> None:
    rem = f" | {remaining} left" if remaining is not None else ""
    icon = "[OK]" if count > 0 else "[WARN] "
    print(f"  [{source:<16}] {icon} {count} results{rem}")


def _finalize(leads: list[dict]) -> list[dict]:
    unique = deduplicate(leads)

    for lead in unique:
        lead["phone"] = normalize_phone(lead.get("phone", ""))

    # No-website leads first (highest outreach priority); then by review count desc
    unique.sort(key=lambda x: (x.get("has_website", True), -x.get("review_count", 0)))

    print(f"\n    Raw: {len(leads)} -> Deduplicated: {len(unique)}")
    return unique


async def discover_leads(
    business_type: str,
    location: str,
    radius_km: int = 5,
    gmaps_key: str = "",
    free_only: bool = False,
) -> list[dict]:
    """Run the Stage-1 Zero-Cost Discovery Waterfall across keyless open sources first.

    Order:
      1. OpenStreetMap Overpass API (3 public mirrors, auto-radius expansion)
      2. Photon OSM Search + Nominatim POI Search (keyless open sources, if < MIN_RESULTS)
      3. Google Maps / Directory RE (keyless browser-header snippet extraction, if < MIN_RESULTS)
      4. Wikidata GeoSearch (keyless SPARQL fallback, if < MIN_RESULTS)
      5. Optional keyed APIs (Google Places / Foursquare / HERE) only if free_only=False

    Returns deduplicated, phone-normalised leads sorted by outreach priority.
    """
    radius_m = radius_km * 1000
    all_leads: list[dict] = []

    # Geocode location (Nominatim -> Photon fallback)
    lat, lon = None, None
    try:
        lat, lon = await geocode_location(location)
        print(f"  [LOC] Geocoded '{location}' -> ({lat:.4f}, {lon:.4f})")
    except ValueError as e:
        print(f"  [ERROR] {e} -- geo-bounded OSM/Photon/HERE sources will be skipped")

    # Source 1: OSM Overpass (3 mirrors, 0 API keys)
    print("\n  [MAP] [OSM Overpass]   Searching...")
    if lat and lon and any(
        quota.has_quota(k) for k in ["overpass_main", "overpass_kumi", "overpass_private"]
    ):
        osm = await search_overpass(business_type, lat, lon, radius_m)
        all_leads.extend(osm)
        rem = sum(
            quota.remaining(k) for k in ["overpass_main", "overpass_kumi", "overpass_private"]
        )
        _print_source_result("OSM Overpass", len(osm), rem)
    else:
        print("  [OSM Overpass]       Quota exhausted or no coordinates")

    if len(all_leads) >= MIN_RESULTS:
        print(f"  [OK] Sufficient results ({len(all_leads)}) -- skipping remaining sources")
        return _finalize(all_leads)

    # Source 2a: Geoapify Places (free 3,000/day tier, no credit card)
    if lat and lon and quota.has_quota("geoapify"):
        geo_leads = await search_geoapify(business_type, location, lat, lon, radius_m)
        if geo_leads:
            all_leads.extend(geo_leads)
            _print_source_result("Geoapify", len(geo_leads), quota.remaining("geoapify"))
            if len(deduplicate(all_leads)) >= MIN_RESULTS:
                return _finalize(all_leads)

    # Source 2b: Photon OSM POI Search (0 API keys)
    if lat and lon:
        print("  [OSM] [Photon Search]  Searching...")
        photon_leads = await search_photon(business_type, location, lat, lon, radius_m)
        all_leads.extend(photon_leads)
        _print_source_result("Photon OSM", len(photon_leads))

        if len(deduplicate(all_leads)) >= MIN_RESULTS:
            return _finalize(all_leads)

    # Source 2b: Nominatim POI Search with extratags (0 API keys)
    if lat and lon:
        print("  [OSM] [Nominatim POI]  Searching...")
        nom_leads = await search_nominatim_poi(business_type, location, lat, lon, radius_m)
        all_leads.extend(nom_leads)
        _print_source_result("Nominatim POI", len(nom_leads))

        if len(deduplicate(all_leads)) >= MIN_RESULTS:
            return _finalize(all_leads)

    # Source 2c: Directory RE (DuckDuckGo HTML dorking + regex extraction, 0 API keys)
    if lat and lon:
        print("  [RE]  [Directory RE]   Searching...")
        re_leads = await search_directory_re(business_type, location, radius_m)
        all_leads.extend(re_leads)
        _print_source_result("Directory RE", len(re_leads))

        if len(deduplicate(all_leads)) >= MIN_RESULTS:
            return _finalize(all_leads)

    # Source 2d: Wikidata SPARQL GeoSearch (0 API keys)
    if lat and lon:
        print("  [WD]  [Wikidata GEO]   Searching...")
        wd_leads = await search_wikidata_poi(business_type, lat, lon, radius_m)
        all_leads.extend(wd_leads)
        _print_source_result("Wikidata", len(wd_leads))

        if len(deduplicate(all_leads)) >= MIN_RESULTS:
            return _finalize(all_leads)

    if free_only:
        return _finalize(all_leads)

    # Source 3 (Optional Paid/Keyed Fallbacks): Google Maps -> Foursquare -> HERE
    print("  [G]   [Google Maps]    Searching...")
    if quota.has_quota("google_maps"):
        gmaps = await search_google_places(business_type, location, radius_m, api_key=gmaps_key)
        all_leads.extend(gmaps)
        _print_source_result("Google Maps", len(gmaps), quota.remaining("google_maps"))
    else:
        print("  [Google Maps]     [WARN] Monthly quota exhausted")

    if len(all_leads) >= MIN_RESULTS:
        return _finalize(all_leads)

    print("        [Foursquare]     Searching...")
    if quota.has_quota("foursquare"):
        fsq = await search_foursquare(business_type, location, radius_m)
        all_leads.extend(fsq)
        _print_source_result("Foursquare", len(fsq), quota.remaining("foursquare"))
    else:
        print("  [Foursquare]         Monthly quota exhausted")

    if len(all_leads) >= MIN_RESULTS:
        return _finalize(all_leads)

    print("        [HERE Places]    Searching...")
    if quota.has_quota("here_places"):
        here = await search_here(business_type, location, radius_m)
        all_leads.extend(here)
        _print_source_result("HERE Places", len(here), quota.remaining("here_places"))
    else:
        print("  [HERE Places]        Daily quota exhausted - resets at midnight")

    return _finalize(all_leads)
