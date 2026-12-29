from dataclasses import replace

from app.engine import History, Listing, bookable, home_rows, recommend, similar, similarity

BHOPAL, DELHI = (23.26, 77.41), (28.61, 77.21)


def home(id, at=BHOPAL, **kw):
    base = dict(title=f"Home {id}", price_weekday=2000, price_weekend=2500, latitude=at[0], longitude=at[1],
                property_type="apartment", area=f"a{id}", amenities=frozenset({"Wifi"}))
    return Listing(id=id, **(base | kw))


def run(homes, history=History(), limit=10, **kw):
    return recommend({h.id: h for h in homes}, homes, history, limit, **kw)


def test_hard_constraints():
    h = home(1, max_guests=2, min_nights=2)
    assert bookable(h, guests=2, nights=2, budget_max=2500)
    assert not bookable(h, guests=3)
    assert not bookable(h, nights=1)
    assert not bookable(h, budget_max=2400)  # the weekend price counts too
    assert not bookable(h, budget_min=2100)
    assert not bookable(h, unavailable={1})


def test_similarity_is_symmetric_and_bounded():
    a, b = home(1), home(2, DELHI, price_weekday=9000, property_type="villa")
    assert similarity(a, b) == similarity(b, a)
    assert abs(similarity(a, a) - 1) < 1e-9 and 0 <= similarity(a, b) < similarity(a, home(3))


def test_history_makes_results_personal():
    homes = [home(1), home(2), home(3, DELHI, popularity=9, host_verified=True)]
    assert run(homes)[0].listing.id == 3
    personal = run(homes, History(saved=[1]))
    assert personal[0].listing.id == 2 and personal[0].reason == "similar_to_your_stays"
    assert 1 not in [r.listing.id for r in personal]  # already saved
    assert 1 in [r.listing.id for r in run(homes, History(saved=[1]), include_known=True)]


def test_stated_preferences():
    homes = [home(1), home(2, property_type="villa", amenities=frozenset({"Pool"}))]
    top = run(homes, History(property_type="Villa", amenities=frozenset({"pool"})))[0]
    assert top.listing.id == 2 and top.reason == "matches_your_preferences"


def test_guest_never_sees_their_own_home():
    assert [r.listing.id for r in run([home(1, host_user_id="me"), home(2)], user_id="me")] == [2]


def test_new_homes_are_neutral_but_badly_rated_ones_sink():
    order = [r.listing.id for r in run([home(1, rating=2.0, review_count=5), home(2), home(3, rating=4.8, review_count=5)])]
    assert order == [3, 2, 1]


def test_one_area_cannot_fill_the_page():
    homes = [home(i, area="x", popularity=50) for i in range(1, 9)] + [home(i) for i in range(20, 30)]
    page = run(homes, limit=10)
    assert len(page) == 10 and sum(r.listing.area == "x" for r in page) == 3
    assert len(run(homes[:8], limit=8)) == 8  # overflow is kept when there is nothing else


def test_near_and_radius():
    homes = [home(1, DELHI), home(2), home(3, latitude=None, longitude=None)]
    assert run(homes, near=BHOPAL)[0].listing.id == 2
    assert [r.listing.id for r in run(homes, near=BHOPAL, radius_km=50)] == [2]


def test_similar_excludes_itself_and_survives_missing_coordinates():
    target = home(1, latitude=None, longitude=None, district="Bhopal")
    homes = [target, home(2, DELHI, district="Delhi"), home(3, district="Bhopal")]
    assert [r.listing.id for r in similar(target, homes, 5)] == [3, 2]
    assert similar(replace(target, id=9), [], 5) == []


def rows(homes, history=History(), **kw):
    return {r.kind if r.kind != "city" else r.city: [x.id for x in r.listings]
            for r in home_rows({h.id: h for h in homes}, homes, history, **kw)}


def test_home_rows_each_have_their_own_logic():
    homes = ([home(i, popularity=20 - i) for i in range(1, 9)]
             + [home(i, rating=4.9, review_count=4) for i in (20, 21)] + [home(22, rating=2.0, review_count=4)]
             + [home(i, DELHI, district="Delhi", state="Delhi") for i in range(30, 34)])
    got = rows(homes)
    assert got["popular"] == list(range(1, 9))
    assert got["top_rated"] == [20, 21]
    assert sorted(got["Delhi"]) == [30, 31, 32, 33]
    assert "for_you" not in got and "near_you" not in got
    assert sorted(rows(homes, near=DELHI)["near_you"]) == [30, 31, 32, 33]
    assert 1 not in rows(homes, History(saved=[1]))["for_you"]


def test_home_rows_never_repeat_a_home_or_show_your_own():
    homes = [home(i, popularity=i, rating=4.5, review_count=3, district="Bhopal", host_user_id="me" if i == 5 else None) for i in range(40)]
    for _ in range(20):
        ids = [i for r in rows(homes, History(saved=[3]), near=BHOPAL, user_id="me", shuffle=True).values() for i in r]
        assert len(ids) == len(set(ids)) and 5 not in ids


def test_refresh_changes_the_row_but_never_lets_weak_homes_in():
    homes = [home(i, popularity=100 - i) for i in range(50)]
    seen = [tuple(rows(homes, shuffle=True)["popular"]) for _ in range(10)]
    assert len(set(seen)) > 5 and max(i for row in seen for i in row) < 16


def test_tiny_and_empty_categories():
    assert rows([home(1)]) == {"all": [1]}
    assert rows([]) == {}
