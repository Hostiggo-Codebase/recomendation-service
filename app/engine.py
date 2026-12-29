"""
The recommendation engine: plain data in, ranked data out, no I/O.

Built on the three-layer design from techwave-rohan/Hostiggo-From-layer-1-to-3:
  1. hard constraints  - drop homes the guest can't book
  2. soft preferences  - how well a home fits this guest
  3. business rules    - trust, quality and variety

It is rule-based on purpose. With ~50 live homes and a handful of bookings there
is nothing to train a model on yet; revisit once there are thousands of bookings.
"""
import math
import random
from dataclasses import dataclass, field

AMENITY_WEIGHT, TYPE_WEIGHT = 0.6, 0.4          # layer 2, stated preferences

HOST_VERIFIED_BOOST = 0.10                      # layer 3
INSTANT_BOOK_BOOST = 0.05
INSTANT_BOOK_SHARE = 0.5
LOW_RATING_PENALTY = -0.15
MIN_RATING, MIN_REVIEWS = 3.5, 3
RATING_WEIGHT, POPULARITY_WEIGHT, NEARBY_WEIGHT = 0.15, 0.10, 0.50
AREA_CAP = 0.30                                 # share of results from one area
NEARBY_KM = 100


@dataclass(frozen=True)
class Listing:
    id: int
    title: str
    price_weekday: float
    price_weekend: float
    max_guests: int = 2
    property_type: str | None = None
    bedrooms: int | None = None
    beds: int | None = None
    bathrooms: int | None = None
    latitude: float | None = None
    longitude: float | None = None
    state: str | None = None
    district: str | None = None
    area: str | None = None
    amenities: frozenset[str] = frozenset()
    images: list[str] = field(default_factory=list)
    instant_book: bool = False
    booking_mode: str | None = None
    cancellation_policy: str | None = None
    min_nights: int = 1
    host_user_id: str | None = None
    host_verified: bool = False
    rating: float | None = None
    review_count: int = 0
    popularity: int = 0


@dataclass(frozen=True)
class History:
    booked: list[int] = field(default_factory=list)
    saved: list[int] = field(default_factory=list)
    property_type: str | None = None
    amenities: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Result:
    listing: Listing
    score: float
    reason: str
    distance_km: float | None = None


def distance_km(lat1: float, lng1: float, lat2: float | None, lng2: float | None) -> float | None:
    if lat2 is None or lng2 is None:
        return None
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(min(1.0, h)))


def _overlap(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def similarity(a: Listing, b: Listing) -> float:
    """0..1: place 35%, price 25%, type 15%, amenities 15%, size 10%."""
    km = distance_km(a.latitude, a.longitude, b.latitude, b.longitude) if a.latitude is not None and a.longitude is not None else None
    if km is not None:
        place = math.exp(-km / NEARBY_KM)
    else:
        place = 1.0 if a.district and a.district == b.district else 0.0
    price = math.exp(-abs(math.log(a.price_weekday / b.price_weekday)))
    same_type = 1.0 if a.property_type and a.property_type == b.property_type else 0.0
    size = min(a.max_guests, b.max_guests) / max(a.max_guests, b.max_guests)
    return 0.35 * place + 0.25 * price + 0.15 * same_type + 0.15 * _overlap(a.amenities, b.amenities) + 0.10 * size


def stated_preference_score(listing: Listing, history: History) -> float | None:
    """Layer 2: match with what the guest told us, or None if they told us nothing."""
    wanted = {a.lower() for a in history.amenities}
    amenity = len(wanted & {a.lower() for a in listing.amenities}) / len(wanted) if wanted else None
    kind = None
    if history.property_type:
        kind = 1.0 if (listing.property_type or "").lower() == history.property_type.lower() else 0.0
    if amenity is not None and kind is not None:
        return AMENITY_WEIGHT * amenity + TYPE_WEIGHT * kind
    return amenity if amenity is not None else kind


def quality_score(listing: Listing, max_popularity: int, likes_instant: bool) -> float:
    """Layer 3. A home with few reviews is new, not bad, so it is left neutral."""
    score = HOST_VERIFIED_BOOST if listing.host_verified else 0.0
    if listing.instant_book and likes_instant:
        score += INSTANT_BOOK_BOOST
    if listing.rating is not None and listing.review_count >= MIN_REVIEWS and listing.rating < MIN_RATING:
        score += LOW_RATING_PENALTY
    elif listing.rating is not None:
        # Few reviews pull towards 4.0 so a single 5-star review can't top the list.
        smoothed = (listing.rating * listing.review_count + 4.0 * MIN_REVIEWS) / (listing.review_count + MIN_REVIEWS)
        score += RATING_WEIGHT * (smoothed - 4.0)
    if max_popularity:
        score += POPULARITY_WEIGHT * math.log1p(listing.popularity) / math.log1p(max_popularity)
    return score


def spread_areas(results: list[Result], limit: int) -> list[Result]:
    """At most 30% of a page from one area; the overflow moves down, it isn't dropped."""
    cap = max(1, math.ceil(AREA_CAP * limit))
    seen: dict[str, int] = {}
    kept, overflow = [], []
    for r in results:
        area = r.listing.area
        if area and seen.get(area, 0) >= cap:
            overflow.append(r)
            continue
        if area:
            seen[area] = seen.get(area, 0) + 1
        kept.append(r)
    return (kept + overflow)[:limit]


def bookable(
    listing: Listing,
    guests: int = 1,
    budget_min: float = 0,
    budget_max: float | None = None,
    nights: int | None = None,
    unavailable: set[int] = frozenset(),
) -> bool:
    """Layer 1: hard constraints."""
    top = max(listing.price_weekday, listing.price_weekend)
    low = min(listing.price_weekday, listing.price_weekend)
    return (
        listing.id not in unavailable
        and listing.max_guests >= guests
        and low >= budget_min
        and (budget_max is None or top <= budget_max)
        and (nights is None or listing.min_nights <= nights)
    )


def recommend(
    catalog: dict[int, Listing],
    candidates: list[Listing],
    history: History,
    limit: int,
    user_id: str | None = None,
    near: tuple[float, float] | None = None,
    radius_km: float | None = None,
    include_known: bool = False,
) -> list[Result]:
    """
    Ranks `candidates` for one guest. `catalog` is only used to look up the homes
    in their history. Homes they already saved or booked are left out unless
    `include_known` (a search should still show them).
    """
    weights = {i: 0.6 for i in history.saved} | {i: 1.0 for i in history.booked}
    liked = [(catalog[i], w) for i, w in weights.items() if i in catalog]
    booked = [catalog[i] for i in history.booked if i in catalog]
    likes_instant = bool(booked) and sum(b.instant_book for b in booked) / len(booked) >= INSTANT_BOOK_SHARE
    max_popularity = max((c.popularity for c in candidates), default=0)

    results = []
    for c in candidates:
        if user_id and c.host_user_id == user_id:
            continue  # their own home
        if not include_known and c.id in weights:
            continue

        km = distance_km(*near, c.latitude, c.longitude) if near else None
        if radius_km is not None and (km is None or km > radius_km):
            continue

        # Best match rather than an average: someone who likes a villa in Goa and a
        # flat in Delhi wants more of each, not something halfway.
        taste = max((w * similarity(home, c) for home, w in liked), default=0.0)
        stated = stated_preference_score(c, history) or 0.0
        nearby = NEARBY_WEIGHT * math.exp(-km / (radius_km or NEARBY_KM)) if km is not None else 0.0
        score = max(taste, stated) + nearby + quality_score(c, max_popularity, likes_instant)

        if taste >= 0.35 and taste >= stated:
            reason = "similar_to_your_stays"
        elif stated >= 0.5:
            reason = "matches_your_preferences"
        elif km is not None and km <= NEARBY_KM:
            reason = "near_you"
        else:
            reason = "popular"
        results.append(Result(c, round(score, 4), reason, round(km, 2) if km is not None else None))

    results.sort(key=lambda r: (-r.score, r.distance_km if r.distance_km is not None else 0, r.listing.id))
    return spread_areas(results, limit)


@dataclass(frozen=True)
class Row:
    kind: str  # for_you | near_you | popular | top_rated | city | all
    title: str
    listings: list[Listing]
    city: str | None = None
    state: str | None = None


ROW_SIZE, MIN_ROW = 8, 2


def _pick(pool: list[Listing], score, shuffle: bool, spread: bool = True) -> list[Listing]:
    """
    One row: the best of `pool`. A refresh picks from the best 2 rows' worth, so
    the homes change but a weak one never gets in.
    """
    best = sorted(pool, key=lambda x: (-score(x), x.id))
    if spread:
        best = [r.listing for r in spread_areas([Result(x, 0, "") for x in best], len(best))]
    best = best[:2 * ROW_SIZE]
    if shuffle:
        # Better homes get better odds: weights fall from 1 to about 0.35 down the list.
        drawn = [(random.random() ** math.exp(i / len(best)), i) for i in range(len(best))]
        best = [best[i] for _, i in sorted(drawn, reverse=True)]
    return best[:ROW_SIZE]


def home_rows(
    catalog: dict[int, Listing],
    pool: list[Listing],
    history: History,
    user_id: str | None = None,
    near: tuple[float, float] | None = None,
    shuffle: bool = False,
) -> list[Row]:
    """Every row of the home screen. A home appears in one row only."""
    pool = [x for x in pool if not (user_id and x.host_user_id == user_id)]
    top_popularity = max((x.popularity for x in pool), default=0)
    used: set[int] = set()

    def quality(x: Listing) -> float:
        return quality_score(x, top_popularity, False)

    def row(kind: str, title: str, homes: list[Listing], score=quality, minimum: int = MIN_ROW, **place) -> Row | None:
        picked = _pick([x for x in homes if x.id not in used], score, shuffle, spread=kind not in ("near_you", "city"))
        if len(picked) < minimum:
            return None
        used.update(x.id for x in picked)
        return Row(kind, title, picked, **place)

    personal = {r.listing.id: r.score for r in recommend(catalog, pool, history, len(pool), user_id)
                if r.reason in ("similar_to_your_stays", "matches_your_preferences")} if pool else {}
    for_you = row("for_you", "Recommended for you", [x for x in pool if x.id in personal], lambda x: personal[x.id])

    near_you = None
    if near:
        km = {x.id: distance_km(*near, x.latitude, x.longitude) for x in pool}
        near_you = row("near_you", "Homestays near you", [x for x in pool if km[x.id] is not None and km[x.id] <= NEARBY_KM],
                       lambda x: math.exp(-km[x.id] / 25) + quality(x))

    # Filled before "popular": few homes have reviews, and popular has plenty to choose from.
    top_rated = row("top_rated", "Top rated homestays",
                    [x for x in pool if x.rating is not None and x.rating >= MIN_RATING],
                    lambda x: (x.rating * x.review_count + 4.0 * MIN_REVIEWS) / (x.review_count + MIN_REVIEWS))
    popular = row("popular", "Popular stays", pool, lambda x: math.log1p(x.popularity) + quality(x))

    cities: dict[tuple[str, str | None], list[Listing]] = {}
    for x in pool:
        if x.district and x.id not in used:
            cities.setdefault((x.district, x.state), []).append(x)
    # Three homes make a row worth opening. Bigger cities come up more often.
    ranked = sorted((c for c in cities if len(cities[c]) >= 3),
                    key=lambda c: (-(random.random() if shuffle else 1) * len(cities[c]), c[0]))
    city_rows = [row("city", f"Popular in {district}", cities[(district, state)], city=district, state=state)
                 for district, state in ranked[:2]]

    rows = [r for r in (for_you, near_you, popular, top_rated, *city_rows) if r]
    # A tiny category (one cottage) fills no row above, but must still show.
    rest = [x for x in pool if x.id not in used]
    if not rows and rest:
        rows.append(row("all", "Stays to explore", rest, minimum=1))
    return rows


def similar(target: Listing, candidates: list[Listing], limit: int) -> list[Result]:
    """Homes like `target`. Being nearby is the point here, so areas aren't spread out."""
    results = [
        Result(c, round(similarity(target, c) + 0.2 * quality_score(c, 0, False), 4), "similar",
               round(d, 2) if (d := distance_km(target.latitude, target.longitude, c.latitude, c.longitude)
                               if target.latitude is not None and target.longitude is not None else None) is not None else None)
        for c in candidates if c.id != target.id
    ]
    results.sort(key=lambda r: (-r.score, r.listing.id))
    return results[:limit]
