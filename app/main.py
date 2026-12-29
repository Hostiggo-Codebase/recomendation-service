import logging
import threading
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from app import data
from app.auth import current_user, viewer_key
from app.engine import History, Listing, Result, bookable, home_rows, recommend, similar
from app.fresh import fresh_or_last



def _warm():
    try:
        data.catalog()
    except httpx.HTTPError:
        logging.getLogger("recommendations").exception("could not load the catalogue at startup; will retry on demand")


@asynccontextmanager
async def lifespan(_: FastAPI):
    threading.Thread(target=_warm, daemon=True).start()  # so the first visitor doesn't wait for it
    yield


app = FastAPI(title="Hostiggo Recommendation Service", version="1.0.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)

User = Annotated[str | None, Depends(current_user)]
Limit = Annotated[int, Query(ge=1, le=50)]
Lat = Annotated[float | None, Query(ge=-90, le=90)]
Lng = Annotated[float | None, Query(ge=-180, le=180)]


@app.exception_handler(httpx.HTTPError)
async def database_unavailable(_: Request, __: httpx.HTTPError):
    return JSONResponse({"detail": "Recommendations are temporarily unavailable"}, 503)


def card(r: Result) -> dict:
    """Same field names as the website's listing rows, so both clients can reuse their card code."""
    x = r.listing
    return {
        "listing_id": x.id,
        "title": x.title,
        "property_type": x.property_type,
        "price_weekday": x.price_weekday,
        "price_weekend": x.price_weekend,
        "num_guests": x.max_guests,
        "num_bedrooms": x.bedrooms,
        "num_beds": x.beds,
        "num_bathrooms": x.bathrooms,
        "latitude": x.latitude,
        "longitude": x.longitude,
        "booking_mode": x.booking_mode,
        "cancellation_policy": x.cancellation_policy,
        "state": x.state,
        "district": x.district,
        "amenities": sorted(x.amenities),
        "listing_media": [{"media_url": u, "is_cover": n == 0} for n, u in enumerate(x.images[:5])],
        "avg_rating": round(x.rating, 1) if x.rating is not None else None,
        "review_count": x.review_count,
        "distance_km": r.distance_km,
        "score": r.score,
        "reason": r.reason,
    }


def check_dates(check_in: date | None, check_out: date | None) -> int | None:
    if (check_in is None) != (check_out is None):
        raise HTTPException(422, "Send both check_in and check_out, or neither")
    if check_in is None:
        return None
    if check_out <= check_in:
        raise HTTPException(422, "check_out must be after check_in")
    return (check_out - check_in).days


@app.get("/health")
def health():
    return {"status": "online"}


def home_card(x: Listing) -> dict:
    """Only what a home screen card draws: this response has up to 48 of them."""
    return {
        "listing_id": x.id,
        "title": x.title,
        "property_type": x.property_type,
        "price_weekday": x.price_weekday,
        "price_weekend": x.price_weekend,
        "state": x.state,
        "district": x.district,
        "listing_media": [{"media_url": x.images[0], "is_cover": True}] if x.images else [],
        "avg_rating": round(x.rating, 1) if x.rating is not None else None,
        "review_count": x.review_count,
    }


@app.get("/home")
def home(
    request: Request, user: User, lat: Lat = None, lng: Lng = None,
    property_type: Annotated[list[str] | None, Query(max_length=10)] = None,
):
    """Every row of the home screen, a new mix each time up to the refresh limit."""
    if (lat is None) != (lng is None):
        raise HTTPException(422, "Send both lat and lng, or neither")
    # About 1 km is close enough, and keeps exact positions out of the cache.
    near = (round(lat, 2), round(lng, 2)) if lat is not None else None

    def make() -> dict:
        catalog = data.catalog()
        pool = [x for x in catalog.values() if not property_type or x.property_type in property_type]
        history = data.history(user) if user else History()
        rows = home_rows(catalog, pool, history, user, near, shuffle=True)
        return {"rows": [
            {"kind": r.kind, "title": r.title, "city": r.city, "state": r.state, "listings": [home_card(x) for x in r.listings]}
            for r in rows
        ]}

    return fresh_or_last(viewer_key(request, user), (near, tuple(sorted(property_type or ()))), make)


@app.get("/similar/{listing_id}")
def similar_stays(listing_id: Annotated[int, Path(ge=1)], user: User, limit: Limit = 6):
    """Homes like this one, for the property page."""
    catalog = data.catalog()
    target = catalog.get(listing_id)
    if not target:
        raise HTTPException(404, "Listing not found")
    pool = [x for x in catalog.values() if not (user and x.host_user_id == user)]
    return {"data": [card(r) for r in similar(target, pool, limit)]}


@app.get("/candidates")
def candidates(
    user: User, check_in: date, check_out: date,
    lat: Annotated[float, Query(ge=-90, le=90)], lng: Annotated[float, Query(ge=-180, le=180)],
    radius_km: Annotated[float, Query(gt=0, le=2000)] = 50,
    guests: Annotated[int, Query(ge=1)] = 1,
    budget_min: Annotated[float, Query(ge=0)] = 0,
    budget_max: Annotated[float | None, Query(gt=0)] = None,
    limit: Limit = 20,
):
    """Ranked search: only homes free for the dates, inside the radius and the budget."""
    if budget_max is not None and budget_min > budget_max:
        raise HTTPException(422, "budget_min cannot be greater than budget_max")
    nights = check_dates(check_in, check_out)
    catalog = data.catalog()
    unavailable = data.unavailable_ids(check_in, check_out)
    pool = [x for x in catalog.values() if bookable(x, guests, budget_min, budget_max, nights, unavailable)]
    history = data.history(user) if user else History()
    results = recommend(catalog, pool, history, limit, user, (lat, lng), radius_km, include_known=True)
    return {"data": [card(r) for r in results]}
