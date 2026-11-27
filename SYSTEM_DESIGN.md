# LeadOS — System Design & Technical Specification

This document defines the internal algorithms, data contracts, rate-limiting rules, and failure-handling mechanisms across the LeadOS pipeline.

---

## 1. Shared Data Contract (Stage 1 & 2 → Stage 3–5)

Every lead passing from **Stage 1 & 2** into downstream stages conforms to the following dictionary / CSV schema:

```json
{
  "session_id": "cafe_pune_1773991591",
  "name": "Brew & Bean",
  "address": "FC Road, Pune",
  "city": "Pune",
  "phone": "+919876543210",
  "email": "hello@brewandbean.in",
  "email_source": "website_scrape",
  "website": "https://brewandbean.in",
  "has_website": true,
  "website_live": true,
  "has_contact_form": false,
  "tech_hints": "wordpress, whatsapp_widget",
  "social_media": "{'instagram': 'brewandbean'}",
  "rating": 4.6,
  "review_count": 120,
  "types": "cafe",
  "opening_hours": "Mo-Su 08:00-22:00",
  "lat": 18.5204,
  "lon": 73.8567,
  "osm_id": "node/12345",
  "source": "osm",
  "merged_sources": "osm, directory_re",
  "status": "READY"
}
```

### Status Assignment Rules
* **`READY`**: Both `email` and `phone` are present.
* **`PARTIAL`**: Either `email` or `phone` is present (candidate for Stage 3 DDG OSINT).
* **`NEW`**: Neither `email` nor `phone` was found in Stage 1/2.

### Downstream Fields Appended by Stages 3–5
* **Stage 3**: `email_quality_score` (`0`–`3`), additional `email`, `phone`, `social_media`.
* **Stage 4**: `score` (`1`–`10`), `priority` (`high`/`medium`/`low`), `reason`, `pain_points`, `suggested_opening`.
* **Stage 5**: `channel` (`email`/`whatsapp`), `batch`, `message_sent`, `sent_at`.

---

## 2. Stage 1 — Zero-Cost Discovery Waterfall Design

### Geocoding Resolution
1. **Primary (`Nominatim`)**: Enforces a 1-second sleep prior to request to comply with OSM usage policy.
2. **Fallback 1 (`Photon`)**: If Nominatim fails or returns empty results, `geocode_photon()` queries `https://photon.komoot.io/api/` (note: GeoJSON returns `[lon, lat]`, swapped to `(lat, lon)`).
3. **Fallback 2 (`Geoapify`)**: If `GEOAPIFY_API_KEY` is configured, `geocode_geoapify()` queries Geoapify Geocoding API v1 (`3,000` free req/day, tracked by `QuotaManager`).

### Overpass Query Strategy (`overpass_scraper.py`)
* **Category Mapping**: Maps 35+ business niches to exact OSM key-value tag pairs (`amenity`, `shop`, `leisure`, `office`, `healthcare`, `tourism`, `craft`).
* **Unmapped Fallback**: Searches across `amenity`, `shop`, `office`, `leisure`, `craft`, `tourism` plus case-insensitive regex `["name"~"<category>",i]`.
* **Mirror Failover & Auto-Expansion**:
  * Rotates across 3 public mirrors (`overpass-api.de`, `overpass.kumi.systems`, `maps.mail.ru/osm/tools/overpass/api/interpreter`), tracked by `QuotaManager`.
  * If `< 5` leads are returned and radius `< 20 km`, doubles search radius (up to `20000 m`) and retries once.

### Waterfall Stopping Criterion
* `MIN_RESULTS = 15`.
* Once deduplicated lead count reaches `>= 15`, remaining discovery sources are skipped to minimize latency and external requests.
* When `free_only=True` (default in `stage1_2_enricher.py`), keyed APIs (`google_places`, `foursquare`, `here_places`) are bypassed completely.

### Lead Prioritization Sort
`_finalize()` sorts leads by `(has_website, -review_count)` so businesses **without websites** (highest conversion potential for web/AI services) appear first.

---

## 3. Stage 2 — Filtering, Deduplication & Open-Source Scraping

### Junk & Chain Filtering (`lead_filter.py`)
Filters run **before** expensive scraping or LLM calls:
* Rejects names `< 3` characters or purely numeric strings.
* Regex-matches `50+` institutional/infrastructure keywords (`canteen`, `hostel mess`, `police station`, `railway station`, `temple`, `atm`, `petrol pump`, `top 10`, `near me`).
* Rejects major corporate chains (`McDonald's`, `KFC`, `Starbucks`, `CCD`, `Domino's`, `Gold's Gym`, `Lakme Salon`, `Apollo Pharmacy`, `DMart`, etc.) and generic single-word OSM stubs (`unknown`, `shop`, `store`).

### Fuzzy Deduplication (`deduplicator.py`)
Two leads `a` and `b` match as duplicates if any of the following hold:
1. **Normalized Domain Match**: Strips scheme (`http://`/`https://`), `www.`, and paths (`https://www.foo.in/contact` == `http://foo.in/`).
2. **Normalized Phone Match**: Last 10 digits match (`len >= 10`).
3. **Fuzzy Name + Spatial/Address Verification**:
   * Strips corporate/category stopwords (`pvt`, `ltd`, `inc`, `cafe`, `shop`, etc.) and requires `rapidfuzz.fuzz.ratio >= 85`.
   * Confirms via **Haversine distance `<= 150 meters`** (when both have valid `lat`/`lon`) **or** `fuzz.partial_ratio(address_a, address_b) >= 60`.
* On collision, non-empty fields (`phone`, `website`, `email`, `opening_hours`, `social_media`) and the highest `rating`/`review_count` are merged, and `merged_sources` preserves provenance.

### Keyless Website Enricher (`stage1_2_enricher.py` + `enricher.py`)
* Runs concurrently with `asyncio.Semaphore(concurrency=5)`.
* Scrapes homepage + common contact paths (`/contact`, `/contact-us`, `/about`, `/get-in-touch`, `/support`).
* Uses `circuit_breaker` state (`output/breaker_state.json`) to skip domains after `3` consecutive failures (auto-resets after `24h`).
* Normalizes extracted phone numbers to E.164 (`+91` default) via `utils/phone_normalizer.py`.

---

## 4. Resilience, Rate Limiting & Anti-Abuse Controls

| Mechanism | Implementation | Behavior |
| :--- | :--- | :--- |
| **HTTP Retries & Backoff** | `utils/request_manager.py` | Exponential backoff with jitter on `429` and timeouts; fast-fail (`return None`) on `403`/`404`. |
| **Challenge Guard** | `services/google_maps_re.py` | Immediately aborts directory scraping if CAPTCHA or anomaly-modal markers appear in HTML. |
| **Quota Persistence** | `utils/rate_limiter.py` | Thread-safe JSON store (`data/quota_state.json`) with automatic daily/monthly calendar rollover. |
| **LLM Fallback** | `services/ai_scorer.py` | Falls back to deterministic `_rule_based_score()` if LLM providers fail or have no keys. |
| **Outreach Pacing** | `services/batch_sender.py` | Enforces batch caps (`50` WA / `150` Email), 25–50s random WhatsApp delays, and 7–8h inter-batch gaps. |

---

## 5. Execution Interfaces

### Standalone Stage 1 & 2 CLI
```bash
cd lead-hunter-pro/server
python -m services.stage1_2_enricher --business cafe --location Pune --radius 5
```

### Python Import (for `automation.py`)
```python
from services.stage1_2_enricher import run_stage1_and_stage2

result = await run_stage1_and_stage2(
    business_type="cafe",
    location="Pune",
    radius_km=5,
    scrape_websites=True,
    save_output=True,
)
leads = result["leads"]
```

### FastAPI Endpoints (`main.py` on `:8000`)
* `POST /api/leads/search` — Async background hunt task (`source_manager` → `enricher` → DB/CSV).
* `GET /api/leads/search/status/{task_id}` — Poll task progress.
* `POST /api/enrich/run` — Enrich `NEW` leads from CSVs.
* `POST /api/outreach/start` — Trigger background Email/WhatsApp batch dispatch.
