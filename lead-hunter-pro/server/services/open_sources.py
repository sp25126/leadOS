"""
open_sources.py - 100% Keyless Open-Source Geo & POI Discovery Sources.

Implements zero-API-key providers built on OpenStreetMap & Wikimedia ecosystems:
1. Photon (Komoot OSM Geocoder + POI Search) - https://photon.komoot.io/api/
2. Nominatim POI Search (with extratags & addressdetails)
3. Wikidata GeoSearch (public SPARQL endpoint for notable venues)
"""

import asyncio
import math
from typing import Optional
from urllib.parse import quote

from utils.request_manager import safe_get

PHOTON_URL = "https://photon.komoot.io/api/"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
WIKIDATA_SPARQL_URL = "https://query.wikidata.org/sparql"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return distance in kilometers between two lat/lon pairs."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


async def geocode_photon(location_str: str) -> Optional[tuple[float, float]]:
    """Free open-source geocoding via Komoot Photon (OSM-based, zero API key)."""
    if not location_str or not location_str.strip():
        return None
    data = await safe_get(
        PHOTON_URL,
        params={"q": location_str.strip(), "limit": 1},
        retries=2,
        base_delay=1.0,
    )
    if isinstance(data, dict):
        features = data.get("features", [])
        if features:
            coords = features[0].get("geometry", {}).get("coordinates", [])
            if len(coords) >= 2:
                # GeoJSON order is [lon, lat]
                return float(coords[1]), float(coords[0])
    return None


async def search_photon(
    business_type: str,
    location_str: str,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    radius_m: int = 5000,
    limit: int = 25,
) -> list[dict]:
    """Search Photon (Komoot OpenStreetMap search) for matching businesses. Zero API key."""
    query = f"{business_type} {location_str}".strip()
    params: dict = {"q": query, "limit": limit}
    if lat is not None and lon is not None:
        params["lat"] = lat
        params["lon"] = lon

    data = await safe_get(PHOTON_URL, params=params, retries=2, base_delay=1.0)
    if not isinstance(data, dict):
        return []

    radius_km = max(radius_m / 1000.0, 1.0)
    leads: list[dict] = []

    for feat in data.get("features", []):
        props = feat.get("properties", {})
        coords = feat.get("geometry", {}).get("coordinates", [])
        f_lon = float(coords[0]) if len(coords) >= 2 else 0.0
        f_lat = float(coords[1]) if len(coords) >= 2 else 0.0

        # Filter out distant results when center coordinates are known
        if lat is not None and lon is not None and f_lat and f_lon:
            if _haversine_km(lat, lon, f_lat, f_lon) > radius_km * 2.0:
                continue

        name = (props.get("name") or "").strip()
        if not name:
            continue

        # Skip pure administrative/city/street records
        osm_key = props.get("osm_key", "")
        osm_value = props.get("osm_value", "")
        if osm_key in ("place", "boundary", "highway"):
            continue

        address = ", ".join(
            filter(
                None,
                [
                    props.get("housenumber", ""),
                    props.get("street", ""),
                    props.get("district", ""),
                    props.get("city", "") or props.get("county", ""),
                    props.get("state", ""),
                    props.get("postcode", ""),
                ],
            )
        )

        leads.append({
            "name": name,
            "address": address,
            "city": (props.get("city") or location_str).strip(),
            "phone": "",
            "website": "",
            "email": "",
            "has_website": False,
            "rating": 0.0,
            "review_count": 0,
            "types": osm_value or osm_key or business_type,
            "opening_hours": "",
            "lat": f_lat,
            "lon": f_lon,
            "source": "photon",
        })

    return leads


async def search_nominatim_poi(
    business_type: str,
    location_str: str,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    radius_m: int = 5000,
    limit: int = 25,
) -> list[dict]:
    """Search Nominatim POIs with extratags (phone, website, email, opening_hours). Zero API key."""
    await asyncio.sleep(1.0)  # Nominatim usage policy: max 1 req/sec
    params: dict = {
        "q": f"{business_type} {location_str}".strip(),
        "format": "jsonv2",
        "addressdetails": 1,
        "extratags": 1,
        "limit": limit,
    }
    if lat is not None and lon is not None:
        # Compute approximate bounding box in degrees
        delta_lat = (radius_m / 1000.0) / 111.0
        delta_lon = delta_lat / max(math.cos(math.radians(lat)), 0.2)
        params["viewbox"] = f"{lon - delta_lon},{lat + delta_lat},{lon + delta_lon},{lat - delta_lat}"
        params["bounded"] = 0

    data = await safe_get(NOMINATIM_URL, params=params, retries=2, base_delay=1.5)
    if not isinstance(data, list):
        return []

    leads: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        category = item.get("category", "")
        if category in ("boundary", "place", "highway"):
            continue

        extratags = item.get("extratags") or {}
        addr_obj = item.get("address") or {}
        name = (item.get("name") or "").strip()
        if not name:
            continue

        raw_phone = (
            extratags.get("phone")
            or extratags.get("contact:phone")
            or extratags.get("mobile")
            or extratags.get("contact:mobile")
            or ""
        )
        phone = "".join(c for c in raw_phone.split(";")[0] if c.isdigit() or c == "+").strip()

        website = (
            extratags.get("website")
            or extratags.get("contact:website")
            or extratags.get("url")
            or ""
        ).strip()
        if website and not website.startswith(("http://", "https://")):
            website = "https://" + website

        email = (extratags.get("email") or extratags.get("contact:email") or "").strip().lower()
        city = (
            addr_obj.get("city")
            or addr_obj.get("town")
            or addr_obj.get("suburb")
            or location_str
        )

        leads.append({
            "name": name,
            "address": item.get("display_name", ""),
            "city": city,
            "phone": phone,
            "website": website,
            "email": email,
            "has_website": bool(website),
            "rating": 0.0,
            "review_count": 0,
            "types": item.get("type") or business_type,
            "opening_hours": extratags.get("opening_hours", ""),
            "lat": float(item.get("lat", 0.0) or 0.0),
            "lon": float(item.get("lon", 0.0) or 0.0),
            "source": "nominatim",
        })

    return leads


async def search_wikidata_poi(
    business_type: str,
    lat: float,
    lon: float,
    radius_m: int = 5000,
    limit: int = 20,
) -> list[dict]:
    """Query Wikidata public SPARQL endpoint for nearby notable businesses/venues. Zero API key."""
    if not lat or not lon:
        return []

    radius_km = max(1, min(int(radius_m / 1000), 25))
    safe_term = quote(business_type.strip().lower(), safe=" ")
    sparql = f"""
    SELECT ?item ?itemLabel ?website ?phone ?coord WHERE {{
      SERVICE wikibase:around {{
        ?item wdt:P625 ?coord .
        bd:serviceParam wikibase:center "Point({lon} {lat})"^^geo:wktLiteral .
        bd:serviceParam wikibase:radius "{radius_km}" .
      }}
      OPTIONAL {{ ?item wdt:P856 ?website . }}
      OPTIONAL {{ ?item wdt:P1329 ?phone . }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
      FILTER(CONTAINS(LCASE(?itemLabel), "{safe_term}"))
    }}
    LIMIT {limit}
    """

    data = await safe_get(
        WIKIDATA_SPARQL_URL,
        params={"query": sparql, "format": "json"},
        retries=1,
        base_delay=1.0,
    )
    if not isinstance(data, dict):
        return []

    bindings = data.get("results", {}).get("bindings", [])
    leads: list[dict] = []
    for row in bindings:
        name = row.get("itemLabel", {}).get("value", "").strip()
        if not name or name.startswith("Q"):
            continue

        website = row.get("website", {}).get("value", "").strip()
        phone = row.get("phone", {}).get("value", "").strip()
        coord_raw = row.get("coord", {}).get("value", "")
        r_lat, r_lon = 0.0, 0.0
        if coord_raw.startswith("Point(") and coord_raw.endswith(")"):
            parts = coord_raw[6:-1].split()
            if len(parts) == 2:
                try:
                    r_lon, r_lat = float(parts[0]), float(parts[1])
                except ValueError:
                    pass

        leads.append({
            "name": name,
            "address": "",
            "phone": "".join(c for c in phone if c.isdigit() or c == "+"),
            "website": website,
            "email": "",
            "has_website": bool(website),
            "rating": 0.0,
            "review_count": 0,
            "types": business_type,
            "opening_hours": "",
            "lat": r_lat,
            "lon": r_lon,
            "source": "wikidata",
        })

    return leads
