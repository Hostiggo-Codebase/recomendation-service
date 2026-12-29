import time
from datetime import date

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app import auth, data
from app.config import settings
from app.engine import History, Listing
from app.main import app

USER = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
client = TestClient(app)
SERVICE = {"Authorization": f"Bearer {settings.recommendation_service_token}"}


def app_token(**claims):
    body = {"sub": USER, "aud": "authenticated", "exp": time.time() + 60} | claims
    return {"Authorization": "Bearer " + jwt.encode(body, settings.supabase_jwt_secret, algorithm="HS256")}


@pytest.fixture(autouse=True)
def fake_data(monkeypatch):
    homes = {i: Listing(id=i, title=f"H{i}", price_weekday=1000, price_weekend=1000, latitude=23, longitude=77,
                        area=str(i), images=["u"]) for i in (1, 2, 3)}
    asked = []
    monkeypatch.setattr(data, "catalog", lambda: homes)
    monkeypatch.setattr(data, "unavailable_ids", lambda a, b: {2})
    monkeypatch.setattr(data, "history", lambda u: asked.append(u) or History(saved=[1]))
    auth._hits.clear()
    return asked


def test_health():
    assert client.get("/health").json() == {"status": "online"}


def test_anonymous_gets_general_results_and_cannot_pick_a_user(fake_data):
    body = client.get("/recommendations", params={"user_id": OTHER}).json()
    assert len(body["data"]) == 3 and body["personalized"] is False and fake_data == []


def test_app_user_comes_from_the_token_not_the_query(fake_data):
    body = client.get("/recommendations", params={"user_id": OTHER}, headers=app_token()).json()
    assert fake_data == [USER] and body["personalized"] is True


def test_website_may_name_the_user(fake_data):
    client.get("/recommendations", params={"user_id": OTHER}, headers=SERVICE)
    assert fake_data == [OTHER]


@pytest.mark.parametrize("headers", [
    {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "},
    app_token(exp=time.time() - 5), app_token(aud="anon"), app_token(sub="not-a-uuid"),
])
def test_bad_tokens_are_rejected(headers):
    assert client.get("/recommendations", headers=headers).status_code == 401


def test_anonymous_rate_limit_does_not_apply_to_the_website(monkeypatch):
    monkeypatch.setattr(settings, "anonymous_requests_per_minute", 2)
    assert [client.get("/recommendations").status_code for _ in range(3)] == [200, 200, 429]
    assert client.get("/recommendations", headers=SERVICE).status_code == 200


def test_dates_filter_unavailable_homes():
    stay = {"check_in": "2030-01-01", "check_out": "2030-01-03"}
    ids = [x["listing_id"] for x in client.get("/recommendations", params=stay).json()["data"]]
    assert sorted(ids) == [1, 3]
    ids = [x["listing_id"] for x in client.get("/candidates", params=stay | {"lat": 23, "lng": 77}).json()["data"]]
    assert sorted(ids) == [1, 3]


@pytest.mark.parametrize("path,params", [
    ("/recommendations", {"check_in": "2030-01-01"}),
    ("/recommendations", {"check_in": "2030-01-02", "check_out": "2030-01-01"}),
    ("/recommendations", {"lat": 23}),
    ("/recommendations", {"limit": 500}),
    ("/candidates", {"check_in": "2030-01-01", "check_out": "2030-01-02", "lat": 1, "lng": 1, "budget_min": 9, "budget_max": 1}),
])
def test_bad_input(path, params):
    assert client.get(path, params=params).status_code == 422


def test_similar():
    assert [x["listing_id"] for x in client.get("/similar/1").json()["data"]] == [2, 3]
    assert client.get("/similar/99").status_code == 404


def test_database_outage_is_a_clean_503(monkeypatch):
    def down():
        raise httpx.ConnectError("down")
    monkeypatch.setattr(data, "catalog", down)
    assert client.get("/recommendations").status_code == 503


def test_refresh_failure_keeps_the_old_catalogue(monkeypatch):
    def down():
        raise httpx.ConnectError("down")
    monkeypatch.setattr(data, "_load_catalog", down)
    monkeypatch.setitem(data._cache, "catalog", {1: "old"})
    monkeypatch.setitem(data._cache, "at", -1e9)
    data._refresh()
    assert data._cache["catalog"] == {1: "old"}


def test_unavailable_covers_bookings_and_host_blocks(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(data, "_select", lambda table, params, schema=None: [{"listing_id": 1 if table == "bookings" else 2}])
    assert data.unavailable_ids(date(2030, 1, 1), date(2030, 1, 2)) == {1, 2}
