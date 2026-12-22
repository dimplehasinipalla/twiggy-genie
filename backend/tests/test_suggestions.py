"""Quick suggestions follow the profile and the time of day, and name only real, safe dishes."""

import re
from datetime import datetime

from app.db import SessionLocal
from app.security import user_from_token
from app.services.suggestions import IST, meal_slot, suggestions_for
from tests.conftest import auth, eval_token

MEAT = re.compile(r"chicken|mutton|fish|prawn|egg|keema|lamb|crab|meat", re.I)


def test_a_vegetarian_never_gets_meat_suggestions(client):
    for city in ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]:
        token = eval_token(client, diet="veg", city=city)
        with SessionLocal() as db:
            user = user_from_token(db, token)
            for hour in (8, 13, 17, 21, 1):
                tips = suggestions_for(db, user, now=datetime(2026, 12, 22, hour, tzinfo=IST))
                assert len(tips) == 4, tips
                assert not any(MEAT.search(t) for t in tips), (city, hour, tips)


def test_named_dishes_are_safe_for_the_profile(client):
    token = eval_token(client, diet="jain", allergens=["dairy"], city="Mumbai")
    with SessionLocal() as db:
        user = user_from_token(db, token)
        from app.guardrails import dish_violations
        from app.services.catalog import _catalog

        safe_names = {
            d.name.split(" (")[0]
            for r in _catalog(db).values()
            if r.city == "Mumbai" and r.is_open
            for d in r.dishes
            if not dish_violations(user, d)
        }
        for tip in suggestions_for(db, user, now=datetime(2026, 12, 22, 13, tzinfo=IST))[:3]:
            dish = re.sub(r" for (two|lunch|breakfast|dinner|evening snack|late-night bite)$", "", tip)
            assert dish in safe_names, tip


def test_time_of_day_changes_the_meal():
    assert meal_slot(datetime(2026, 12, 22, 8, tzinfo=IST))[0] == "breakfast"
    assert meal_slot(datetime(2026, 12, 22, 13, tzinfo=IST))[0] == "lunch"
    assert meal_slot(datetime(2026, 12, 22, 17, tzinfo=IST))[0] == "evening snack"
    assert meal_slot(datetime(2026, 12, 22, 20, tzinfo=IST))[0] == "dinner"
    assert meal_slot(datetime(2026, 12, 22, 2, tzinfo=IST))[0] == "late-night bite"


def test_suggestions_endpoint(client):
    body = client.get("/api/suggestions", headers=auth(eval_token(client, diet="eggetarian"))).json()
    assert body["meal"] and len(body["suggestions"]) == 4
