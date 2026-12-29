# Hostiggo recommendation service

FastAPI service that ranks live Hostiggo homes for a guest. Used by the website and the mobile app. Read-only: it never writes to the database.

## Endpoints

| Endpoint | Use |
|---|---|
| `GET /health` | Liveness check |
| `GET /recommendations` | Home screen. Optional: `limit`, `lat`+`lng`, `check_in`+`check_out`, `guests`, `property_type` (repeatable) |
| `GET /similar/{listing_id}` | "Homes like this" on the property page. Optional: `limit` |
| `GET /candidates` | Ranked search for exact dates. Needs `check_in`, `check_out`, `lat`, `lng`; optional `radius_km`, `guests`, `budget_min`, `budget_max`, `limit` |

Interactive docs are at `/docs`.

## Who is asking

- **Website server:** `Authorization: Bearer <RECOMMENDATION_SERVICE_TOKEN>`, plus `user_id` for a signed-in guest.
- **Mobile app:** `Authorization: Bearer <the guest's Supabase access token>`. The service token must never go in the app: anything bundled in an app can be extracted.
- **No header:** general, non-personal results, limited to 120 requests a minute per IP.

## How it ranks

1. **Hard limits:** guests, budget, minimum nights, radius, live bookings and nights the host blocked.
2. **Fit:** similarity to homes the guest booked or saved (place, price, type, amenities, size), or their stated preferences.
3. **Trust and variety:** verified hosts, ratings, popularity, and at most 30% of a page from one area. A home with few reviews is treated as new, not bad.

The three-layer design comes from [Hostiggo-From-layer-1-to-3](https://github.com/techwave-rohan/Hostiggo-From-layer-1-to-3). All weights are constants at the top of `app/engine.py`. It is rule-based because there are too few bookings to train a model yet.

## Run it

```sh
cp .env.example .env   # fill it in
pip install -r requirements.txt pytest
python -m pytest -q
uvicorn app.main:app --reload
```
