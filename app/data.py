"""All database reads. Read-only: this service never writes."""
import logging
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx

from app.config import settings
from app.engine import History, Listing

logger = logging.getLogger("recommendations")

PAGE = 1000
CANCELLED = 3  # booking_status.status_id
_client = httpx.Client(
    base_url=f"{settings.supabase_url.rstrip('/')}/rest/v1/",
    headers={"apikey": settings.supabase_service_key, "Authorization": f"Bearer {settings.supabase_service_key}"},
    timeout=8,
)


def _select(table: str, params: dict, schema: str | None = None) -> list[dict]:
    rows: list[dict] = []
    while True:
        res = _client.get(
            table,
            params={**params, "limit": PAGE, "offset": len(rows)},
            headers={"Accept-Profile": schema or settings.db_schema},
        )
        res.raise_for_status()
        page = res.json()
        rows += page
        if len(page) < PAGE:
            return rows


LISTING_FIELDS = (
    "listing_id,title,price_weekday,price_weekend,num_guests,num_bedrooms,num_beds,num_bathrooms,"
    "latitude,longitude,booking_mode,cancellation_policy,min_nights,host_uuid,location_id,pincode,property_type_id"
)


def _load_catalog() -> dict[int, Listing]:
    rows = _select("listings", {
        "select": LISTING_FIELDS, "is_active": "eq.true", "delisted_at": "is.null", "order": "listing_id",
    })
    if not rows:
        return {}
    ids = [r["listing_id"] for r in rows]

    def by_listing(table: str, select: str, **filters) -> dict[int, list[dict]]:
        grouped: dict[int, list[dict]] = {}
        for i in range(0, len(ids), 200):  # keeps the URL short
            chunk = ",".join(map(str, ids[i:i + 200]))
            for row in _select(table, {"select": select, "listing_id": f"in.({chunk})", "order": "listing_id", **filters}):
                grouped.setdefault(row["listing_id"], []).append(row)
        return grouped

    media = by_listing("listing_media", "listing_id,media_url,is_cover")
    links = by_listing("listing_amenities", "listing_id,amenity_id")
    reviews = by_listing("review", "listing_id,rating")
    saves = by_listing("wishlists", "listing_id,user_id")
    booked = by_listing("bookings", "listing_id,user_id,status_id", status_id=f"neq.{CANCELLED}")

    amenities = {a["amenity_id"]: a["name"] for a in _select("amenities", {"select": "amenity_id,name", "order": "amenity_id"})}
    types = {t["id"]: t["type_id"] for t in _select("property_types", {"select": "id,type_id", "order": "id"})}
    hosts = {h["host_uuid"]: h for h in _select("host", {"select": "host_uuid,user_id,is_verified", "order": "host_uuid"})}
    places = {}
    location_ids = sorted({r["location_id"] for r in rows if r["location_id"]})
    for i in range(0, len(location_ids), 200):
        chunk = ",".join(map(str, location_ids[i:i + 200]))
        for p in _select("locations", {"select": "location_id,state,district", "location_id": f"in.({chunk})", "order": "location_id"}):
            places[p["location_id"]] = p

    catalog = {}
    for r in rows:
        i = r["listing_id"]
        # A home nobody can see or price isn't worth recommending.
        if not r["price_weekday"] or i not in media:
            continue
        host = hosts.get(r["host_uuid"]) or {}
        place = places.get(r["location_id"]) or {}
        ratings = [x["rating"] for x in reviews.get(i, []) if x["rating"]]
        catalog[i] = Listing(
            id=i,
            title=r["title"],
            property_type=types.get(r["property_type_id"]),
            price_weekday=float(r["price_weekday"]),
            price_weekend=float(r["price_weekend"] or r["price_weekday"]),
            max_guests=r["num_guests"] or 1,
            bedrooms=r["num_bedrooms"], beds=r["num_beds"], bathrooms=r["num_bathrooms"],
            latitude=float(r["latitude"]) if r["latitude"] is not None else None,
            longitude=float(r["longitude"]) if r["longitude"] is not None else None,
            state=place.get("state"), district=place.get("district"),
            area=str(r["pincode"] or r["location_id"] or "") or None,
            amenities=frozenset(amenities[x["amenity_id"]] for x in links.get(i, []) if x["amenity_id"] in amenities),
            images=[m["media_url"] for m in sorted(media[i], key=lambda m: not m["is_cover"]) if m["media_url"]],
            instant_book=r["booking_mode"] == "auto",
            booking_mode=r["booking_mode"],
            cancellation_policy=r["cancellation_policy"],
            min_nights=r["min_nights"] or 1,
            host_user_id=host.get("user_id"), host_verified=host.get("is_verified") is True,
            rating=sum(ratings) / len(ratings) if ratings else None, review_count=len(ratings),
            popularity=len({x["user_id"] for x in saves.get(i, [])}) + 2 * len({x["user_id"] for x in booked.get(i, [])}),
        )
    return catalog


_lock = threading.Lock()
_cache: dict = {"at": 0.0, "catalog": None}


def _refresh() -> None:
    with _lock:
        if _cache["catalog"] is not None and time.monotonic() - _cache["at"] < settings.catalog_ttl_seconds:
            return  # another thread just did it
        try:
            _cache["catalog"] = _load_catalog()
        except httpx.HTTPError:
            if _cache["catalog"] is None:
                raise
            logger.exception("catalogue refresh failed; serving the previous copy")
        _cache["at"] = time.monotonic()


def catalog() -> dict[int, Listing]:
    """Live listings. Loading takes seconds, so once loaded it is refreshed in the background."""
    # shortcut: whole catalogue in memory; move filtering into SQL past roughly 10k listings.
    if _cache["catalog"] is None:
        _refresh()
    elif time.monotonic() - _cache["at"] >= settings.catalog_ttl_seconds and not _lock.locked():
        threading.Thread(target=_refresh, daemon=True).start()
    return _cache["catalog"]


def unavailable_ids(check_in: date, check_out: date) -> set[int]:
    """Listings with a live booking, or a night the host has blocked, inside the stay."""
    booked = _select("bookings", {
        "select": "listing_id", "status_id": f"neq.{CANCELLED}", "order": "booking_id",
        "start_date": f"lt.{check_out}", "end_date": f"gt.{check_in}",
    })
    blocked = _select("listing_calendar", {
        "select": "listing_id", "is_available": "eq.false", "order": "calendar_id",
        "and": f"(date.gte.{check_in},date.lt.{check_out})",
    })
    return {r["listing_id"] for r in booked + blocked}


_pool = ThreadPoolExecutor(12)
_histories: OrderedDict[str, tuple[float, History]] = OrderedDict()


def history(user_id: str) -> History:
    """What we know about this guest: bookings, saved homes and stated preferences. Kept for a minute."""
    known = _histories.get(user_id)
    if known and time.monotonic() - known[0] < 60:
        return known[1]
    mine = {"user_id": f"eq.{user_id}"}
    booked, saved, prefs = (q.result() for q in [
        _pool.submit(_select, "bookings", {**mine, "select": "listing_id", "status_id": f"neq.{CANCELLED}", "order": "booking_id"}),
        _pool.submit(_select, "wishlists", {**mine, "select": "listing_id", "order": "created_at"}),
        _pool.submit(_select, "guest_preferences", {
            **mine, "select": "preferred_property_type,preferred_amenities", "order": "user_id"}, "public"),
    ])
    pref = prefs[0] if prefs else {}
    result = History(
        booked=[r["listing_id"] for r in booked],
        saved=[r["listing_id"] for r in saved],
        property_type=pref.get("preferred_property_type"),
        amenities=frozenset(pref.get("preferred_amenities") or []),
    )
    with _lock:
        _histories[user_id] = (time.monotonic(), result)
        if len(_histories) > 10_000:
            _histories.popitem(last=False)
    return result
