"""
stage1_2_enricher.py - Standalone Stage 1 + Stage 2 Zero-Key Enricher.

Built exclusively on 100% free, keyless open sources:
  - Stage 1: OSM Overpass (3 mirrors) + Photon OSM + Nominatim POI + Directory RE + Wikidata
  - Stage 2: Junk Filter (50+ patterns) + Fuzzy Deduplication + Phone Normalization
  - Open-Source Website Enricher: Scrapes discovered business websites (homepage + /contact)
    for emails, phones, social links, tech stack hints, and contact form detection.

Usage (CLI):
  python -m services.stage1_2_enricher --business cafe --location Pune --radius 5
"""

import argparse
import ast
import asyncio
import csv
import json
import os
import time
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

from services.source_manager import discover_leads
from services.lead_filter import filter_leads
from services.deduplicator import deduplicate
from services.enricher import scrape_website
from utils.phone_normalizer import normalize_phone


def _merge_social_str(existing_str: str, scraped_social: dict) -> str:
    """Safely merge OSM social dict string with website-scraped social dict."""
    merged: dict = {}
    if existing_str:
        try:
            parsed = ast.literal_eval(existing_str)
            if isinstance(parsed, dict):
                merged.update(parsed)
        except Exception:
            pass
    if scraped_social:
        for k, v in scraped_social.items():
            if v and k not in merged:
                merged[k] = v
    return str(merged) if merged else ""


async def _enrich_single_open_source(lead: dict, sem: asyncio.Semaphore) -> dict:
    """Enrich a single lead using zero-key website scraping and tag normalization."""
    out = lead.copy()
    website = (out.get("website") or "").strip()

    if website:
        async with sem:
            web = await scrape_website(website)
        out["website_live"] = web["is_live"]
        out["has_contact_form"] = web["has_contact_form"]

        if web["tech_hints"]:
            out["tech_hints"] = ", ".join(web["tech_hints"])

        if web["emails"] and not out.get("email"):
            out["email"] = web["emails"][0]
            out["email_source"] = "website_scrape"

        if web["phones_from_web"] and not out.get("phone"):
            out["phone"] = normalize_phone(web["phones_from_web"][0])

        if web["social"]:
            out["social_media"] = _merge_social_str(
                out.get("social_media", ""), web["social"]
            )
    else:
        out.setdefault("website_live", False)
        out.setdefault("has_contact_form", False)
        out.setdefault("tech_hints", "")

    # Normalize phone one final time
    out["phone"] = normalize_phone(out.get("phone", ""))

    # Determine Stage-2 readiness status (for downstream Stage 3-5 consumption)
    if out.get("email") and out.get("phone"):
        out["status"] = "READY"
    elif out.get("email") or out.get("phone"):
        out["status"] = "PARTIAL"
    else:
        out["status"] = "NEW"

    return out


async def run_stage1_and_stage2(
    business_type: str,
    location: str,
    radius_km: int = 5,
    scrape_websites: bool = True,
    concurrency: int = 5,
    save_output: bool = True,
    output_dir: Optional[str] = None,
) -> dict:
    """
    Execute Stage 1 (Zero-Key Discovery) + Stage 2 (Filter, Dedup & Open-Source Enrichment).

    Returns:
        dict with keys: session_id, stats, leads, dropped, csv_path, json_path
    """
    ts = int(time.time())
    session_id = f"{business_type}_{location}_{ts}".replace(" ", "_").lower()

    print(f"\n{'='*60}")
    print(f"[STAGE 1+2] Zero-Key Open-Source Pipeline")
    print(f"  Query    : {business_type} in {location} (radius={radius_km}km)")
    print(f"  Session  : {session_id}")
    print(f"{'='*60}")

    # STAGE 1: Zero-Key Discovery Waterfall (OSM Overpass + Photon + Nominatim + Directory RE + Wikidata)
    raw_leads = await discover_leads(
        business_type=business_type,
        location=location,
        radius_km=radius_km,
        gmaps_key="",
        free_only=True,
    )

    # STAGE 2a: Smart Junk & Chain Filtering
    filtered_leads, dropped_leads = filter_leads(raw_leads)

    # STAGE 2b: Fuzzy Deduplication
    deduped_leads = deduplicate(filtered_leads)

    # STAGE 2c: Open-Source Website Enrichment (no API keys)
    if scrape_websites and deduped_leads:
        print(f"\n[ENRICH] Scraping {sum(1 for l in deduped_leads if l.get('website'))} discovered websites...")
        sem = asyncio.Semaphore(concurrency)
        enriched_leads = await asyncio.gather(
            *[_enrich_single_open_source(l, sem) for l in deduped_leads]
        )
        enriched_leads = list(enriched_leads)
    else:
        enriched_leads = deduped_leads
        for l in enriched_leads:
            l["phone"] = normalize_phone(l.get("phone", ""))
            l.setdefault("status", "NEW")

    for l in enriched_leads:
        l["session_id"] = session_id
        if not l.get("city"):
            l["city"] = location

    stats = {
        "discovered_raw": len(raw_leads),
        "dropped_junk": len(dropped_leads),
        "after_filter_dedup": len(enriched_leads),
        "with_phone": sum(1 for l in enriched_leads if l.get("phone")),
        "with_email": sum(1 for l in enriched_leads if l.get("email")),
        "with_website": sum(1 for l in enriched_leads if l.get("website")),
        "ready": sum(1 for l in enriched_leads if l.get("status") == "READY"),
        "partial": sum(1 for l in enriched_leads if l.get("status") == "PARTIAL"),
        "sources": sorted({l.get("source", "") for l in enriched_leads if l.get("source")}),
    }

    csv_path = ""
    json_path = ""
    if save_output and enriched_leads:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out_dir = output_dir or os.path.join(base_dir, "output")
        os.makedirs(out_dir, exist_ok=True)

        csv_path = os.path.join(out_dir, f"leads_{session_id}.csv")
        json_path = os.path.join(out_dir, f"leads_{session_id}.json")

        all_keys: list[str] = []
        seen_keys: set[str] = set()
        for row in enriched_leads:
            for k in row.keys():
                if k not in seen_keys:
                    seen_keys.add(k)
                    all_keys.append(k)

        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=all_keys)
            writer.writeheader()
            writer.writerows(enriched_leads)

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump({"session_id": session_id, "stats": stats, "leads": enriched_leads}, f, indent=2)

    print(f"\n[STAGE 1+2 COMPLETE]")
    print(f"  Discovered : {stats['discovered_raw']} -> Valid/Unique: {stats['after_filter_dedup']} (Dropped: {stats['dropped_junk']})")
    print(f"  Phones     : {stats['with_phone']} | Emails: {stats['with_email']} | Websites: {stats['with_website']}")
    print(f"  Sources    : {', '.join(stats['sources']) or 'none'}")
    if csv_path:
        print(f"  Saved CSV  : {csv_path}")
    print(f"{'='*60}\n")

    return {
        "session_id": session_id,
        "stats": stats,
        "leads": enriched_leads,
        "dropped": dropped_leads,
        "csv_path": csv_path,
        "json_path": json_path,
    }


def main():
    parser = argparse.ArgumentParser(description="LeadOS Stage 1 & 2 Zero-Key Open-Source Enricher")
    parser.add_argument("--business", "-b", required=True, help="Business type (e.g., cafe, gym, clinic)")
    parser.add_argument("--location", "-l", required=True, help="City or area (e.g., Pune, Ahmedabad)")
    parser.add_argument("--radius", "-r", type=int, default=5, help="Search radius in km (default: 5)")
    parser.add_argument("--no-scrape", action="store_true", help="Skip website scraping step")
    args = parser.parse_args()

    asyncio.run(
        run_stage1_and_stage2(
            business_type=args.business,
            location=args.location,
            radius_km=args.radius,
            scrape_websites=not args.no_scrape,
        )
    )


if __name__ == "__main__":
    main()
