# Hostiggo recommendation service

FastAPI service that ranks live Hostiggo homes for a guest. Used by the website and the mobile app. Read-only: it never writes to the database.

## Endpoints

| Endpoint | Use |
|---|---|
| `GET /health` | Liveness check |
| `GET /home` | Every row of the home screen. Optional: `lat`+`lng`, `property_type` (repeatable) |
| `GET /similar/{listing_id}` | "Homes like this" on the property page. Optional: `limit` |
| `GET /candidates` | Ranked search for exact dates. Needs `check_in`, `check_out`, `lat`, `lng`; optional `radius_km`, `guests`, `budget_min`, `budget_max`, `limit` |

Interactive docs are at `/docs`.

## Who is asking

- **Website server:** `Authorization: Bearer <RECOMMENDATION_SERVICE_TOKEN>`, plus `user_id` for a signed-in guest.
- **Mobile app:** `Authorization: Bearer <the guest's Supabase access token>`. The service token must never go in the app: anything bundled in an app can be extracted.
- **No header:** general, non-personal results, limited to 120 requests a minute per IP.

## Home screen rows

Titles and order come from here, so rows can change without an app release: Recommended for you (bookings, saves, preferences), Homestays near you, Popular stays (bookings and saves), Top rated homestays (reviews), and up to two city rows. A home appears once. Each row picks from its best 16. "Newest homestays" is the one row the clients read straight from the database.

## How it ranks

1. **Hard limits:** guests, budget, minimum nights, radius, live bookings and nights the host blocked.
2. **Fit:** similarity to homes the guest booked or saved (place, price, type, amenities, size), or their stated preferences.
3. **Trust and variety:** verified hosts, ratings, popularity, and at most 30% of a page from one area. A home with few reviews is treated as new, not bad.

The three-layer design comes from [Hostiggo-From-layer-1-to-3](https://github.com/techwave-rohan/Hostiggo-From-layer-1-to-3). All weights are constants at the top of `app/engine.py`. It is rule-based because there are too few bookings to train a model yet.

## Refreshing

Every `/home` call returns a new mix, up to 20 per viewer in 10 minutes (`FRESH_LIMIT`, `FRESH_WINDOW_SECONDS`). After that the viewer gets their last picks again with `"cached": true`, never an error. The website's server names signed-out visitors with an `X-Visitor` header (a hash) so they don't share one limit.

## Run it

```sh
cp .env.example .env   # fill it in
pip install -r requirements.txt pytest
python -m pytest -q
uvicorn app.main:app --reload
```
