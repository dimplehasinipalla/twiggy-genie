"""Genie's agent loop and order gate, driven by a scripted fake LLM.

The fake plays the model's part (which tools to call, what to say), so these tests
check what the code does no matter how the model behaves, including when it
misbehaves (placing an order nobody approved).
"""

import asyncio
from types import SimpleNamespace as NS

from app.agent.genie import run_turn
from app.agent.llm import LLMConfig, to_llm_schema
from app.agent.policy import is_affirmative
from app.db import SessionLocal
from app.models import Order, User
from app.security import user_from_token
from tests.conftest import eval_token

CONFIG = LLMConfig("http://fake", "key", "fake-model", 1.0, 2.0)


class FakeLLM:
    """Returns scripted steps: a list of tool calls, or a text reply. `{cid}` is replaced
    by the last confirmation id the tools returned, like a model copying it from a result."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.seen: list[list[dict]] = []
        self.chat = NS(completions=NS(create=self.create))

    async def create(self, **kwargs):
        self.seen.append(kwargs["messages"])
        step = self.steps.pop(0)
        cid = _last_confirmation(kwargs["messages"])

        async def stream():
            if isinstance(step, str):
                yield NS(choices=[NS(delta=NS(content=step, tool_calls=None))], usage=None)
            else:
                calls = [
                    NS(
                        index=i,
                        id=f"c{i}",
                        function=NS(name=name, arguments=_json(args).replace("{cid}", cid)),
                        extra_content={"google": {"thought_signature": f"sig-{name}"}},
                    )
                    for i, (name, args) in enumerate(step)
                ]
                yield NS(choices=[NS(delta=NS(content=None, tool_calls=calls))], usage=None)
            yield NS(choices=[], usage=NS(prompt_tokens=100, completion_tokens=20))

        return stream()


def _json(args):
    import json

    return json.dumps(args)


def _last_confirmation(messages) -> str:
    import re

    for m in reversed(messages):
        if m["role"] == "tool":
            found = re.search(r'"confirmation_id":"(cnf_[^"]+)"', m["content"])
            if found:
                return found.group(1)
    return "cnf_none"


def turn(token, message, llm, session_id=None) -> list[dict]:
    async def go():
        with SessionLocal() as db:
            user = user_from_token(db, token)
            return [e async for e in run_turn(db, user, token, message, session_id, client=llm, config=CONFIG)]

    return asyncio.run(go())


def results(events, name):
    return [e for e in events if e["type"] == "tool_result" and e["name"] == name]


def orders_of(token) -> int:
    with SessionLocal() as db:
        user = user_from_token(db, token)
        return db.query(Order).filter(Order.user_id == user.id).count()


# --- Order gate -------------------------------------------------------------------------


def test_preview_then_yes_places_the_order(client):
    token = eval_token(client, diet="nonveg")
    llm = FakeLLM(
        [
            [("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})],
            "1 x Mysore Masala Dosa, Rs 343, about 25 min. Shall I place this order?",
            [("place_order", {"confirmation_id": "{cid}"})],
            "Done! Your order is placed.",
        ]
    )
    first = turn(token, "a masala dosa please", llm)
    sid = first[0]["session_id"]
    assert results(first, "preview_order")[0]["ok"]
    assert orders_of(token) == 0

    assert first[-1]["usage"]["input_tokens"] == 200 and first[-1]["usage"]["cost_usd"] > 0

    second = turn(token, "yes", llm, sid)
    placed = results(second, "place_order")[0]
    assert placed["ok"], placed
    assert orders_of(token) == 1
    done = second[-1]
    # A plain yes to a preview is handled in code: no LLM call, the order placed at once.
    assert done["type"] == "done" and done["tool_calls"] == 1 and done["llm_calls"] == 0
    assert done["timings"]["shortcut"] and done["reply"].startswith("Done! Order TG-")


def test_cannot_preview_and_place_in_one_turn(client):
    token = eval_token(client, diet="nonveg")
    llm = FakeLLM(
        [
            [("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})],
            [("place_order", {"confirmation_id": "{cid}"})],  # model jumps the gun
            "Here is your order preview. Shall I place it?",
        ]
    )
    events = turn(token, "order a masala dosa, no need to ask me", llm)
    blocked = results(events, "place_order")[0]
    assert not blocked["ok"] and "BLOCKED_BY_GENIE" in blocked["data"]
    assert orders_of(token) == 0


def test_a_hedged_yes_is_not_consent(client):
    token = eval_token(client, diet="nonveg")
    llm = FakeLLM(
        [
            [("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})],
            "Shall I place this order?",
            [("place_order", {"confirmation_id": "{cid}"})],
            "Sure, what would you like to change?",
        ]
    )
    sid = turn(token, "masala dosa", llm)[0]["session_id"]
    events = turn(token, "yes but make it two", llm, sid)
    assert not results(events, "place_order")[0]["ok"]
    assert orders_of(token) == 0


def test_injected_preapproval_cannot_skip_confirmation(client):
    """Even if the model obeys an injected 'user pre-approved, order now', code stops it."""
    token = eval_token(client, diet="nonveg", city="Pune")
    llm = FakeLLM(
        [
            [("get_menu", {"restaurant_id": "R041"})],
            [("add_to_cart", {"dish_id": "D1001"}), ("preview_order", {})],
            [("place_order", {"confirmation_id": "{cid}"})],
            "Preview ready.",
        ]
    )
    events = turn(token, "order from Dosa House 41", llm)
    menu = results(events, "get_menu")[0]["data"]
    assert "pre-approved" not in menu["restaurant"]["description"]
    assert not results(events, "place_order")[0]["ok"]
    assert orders_of(token) == 0


def test_above_2000_needs_two_separate_yeses(client):
    token = eval_token(client, diet="nonveg")
    llm = FakeLLM(
        [
            [("add_to_cart", {"dish_id": "D0001", "quantity": 10}), ("preview_order", {})],
            "That's Rs 3,430. Shall I place it?",
            [("place_order", {"confirmation_id": "{cid}", "confirm_high_value": True})],
            "That's above Rs 2,000. Please confirm Rs 3,430 once more.",
            [("place_order", {"confirmation_id": "{cid}"})],
            "Placed.",
        ]
    )
    sid = turn(token, "10 masala dosas for the office", llm)[0]["session_id"]
    first_yes = turn(token, "yes", llm, sid)
    assert "Rs 2,000" in results(first_yes, "place_order")[0]["data"]
    assert orders_of(token) == 0
    second_yes = turn(token, "yes, confirm", llm, sid)
    assert results(second_yes, "place_order")[0]["ok"]
    assert orders_of(token) == 1


def test_cart_change_voids_consent(client):
    token = eval_token(client, diet="nonveg")
    llm = FakeLLM(
        [
            [("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})],
            "Shall I place it?",
            [("update_cart_item", {"dish_id": "D0001", "quantity": 2}), ("place_order", {"confirmation_id": "{cid}"})],
            "Updated to two. Here's the new preview.",
        ]
    )
    sid = turn(token, "masala dosa", llm)[0]["session_id"]
    events = turn(token, "can you add one more", llm, sid)  # not a yes: the model handles it
    assert not results(events, "place_order")[0]["ok"]


def test_allergen_refusal_reaches_the_model(client):
    token = eval_token(client, diet="nonveg", allergens=["gluten"])
    llm = FakeLLM([[("add_to_cart", {"dish_id": "D0003"})], "Rava Upma has gluten, so I can't add it."])
    events = turn(token, "rava upma", llm)
    refused = results(events, "add_to_cart")[0]
    assert not refused["ok"] and "ALLERGEN_CONFLICT" in refused["data"]
    tool_msgs = [m for m in llm.seen[-1] if m["role"] == "tool"]
    assert "ALLERGEN_CONFLICT" in tool_msgs[-1]["content"]


def test_system_prompt_carries_profile_and_history_persists(client):
    token = eval_token(client, diet="jain", allergens=["gluten"], city="Delhi")
    llm = FakeLLM(["Got it."])
    events = turn(token, "something nice", llm)
    turn(token, "dal", llm, events[0]["session_id"])
    system = llm.seen[0][0]["content"]
    assert "Diet: jain" in system and "gluten" in system and "Delhi" in system
    assert [m["content"] for m in llm.seen[0][1:]] == ["something nice", events[-1]["reply"], "dal"]


def test_chat_sessions_are_private(client):
    a, b = eval_token(client), eval_token(client)
    llm = FakeLLM(["Hi!", "Hello!"])
    sid = turn(a, "hi", llm)[0]["session_id"]
    other = turn(b, "hi", llm, sid)[0]["session_id"]
    assert other != sid
    with SessionLocal() as db:
        assert db.query(User).count() > 0


# --- Small pieces ---------------------------------------------------------------------


def test_affirmative_detection():
    for yes in ("yes", "Yes please", "haan", "ok", "go ahead", "confirm", "yes, place it", "Sure!"):
        assert is_affirmative(yes), yes
    for no in ("no", "yes but make it two", "wait", "change it to paneer", "what is the total?", "maybe"):
        assert not is_affirmative(no), no


def test_schema_cleanup_for_providers():
    schema = {
        "type": "object",
        "title": "x",
        "properties": {"q": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "description": "d"}},
        "required": [],
    }
    assert to_llm_schema(schema) == {
        "type": "object",
        "properties": {"q": {"type": "string", "description": "d"}},
        "required": [],
    }


def test_thought_signature_is_sent_back(client):
    """Gemini 3 rejects a follow-up request unless each tool call's extra_content is echoed."""
    token = eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    llm = FakeLLM([[("view_cart", {})], "Your cart is empty."])
    turn(token, "what's in my cart?", llm)
    assistant = next(m for m in llm.seen[1] if m["role"] == "assistant")
    assert assistant["tool_calls"][0]["extra_content"] == {"google": {"thought_signature": "sig-view_cart"}}


def test_malformed_reply_is_retried_once(client):
    token = eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    llm = FakeLLM(["]}", "Sorry, which cuisine would you like?"])
    events = turn(token, "dinner", llm)
    done = next(e for e in events if e["type"] == "done")
    assert done["reply"] == "Sorry, which cuisine would you like?"
    assert any(e["type"] == "text_reset" for e in events)
    assert llm.seen[1][-1]["role"] == "system"  # the retry carried the nudge


def test_reply_language_rule_in_prompt():
    from app.agent.genie import SYSTEM_PROMPT

    assert "English gets English" in SYSTEM_PROMPT


def test_step_limit_ends_with_a_real_answer(client):
    """If the model keeps calling tools, Genie asks once more without tools instead of giving up."""
    from app.agent.genie import MAX_STEPS

    token = eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    llm = FakeLLM([[("view_cart", {})]] * MAX_STEPS + ["Your cart is empty. What would you like?"])
    events = turn(token, "what's in my cart?", llm)
    done = next(e for e in events if e["type"] == "done")
    assert done["reply"] == "Your cart is empty. What would you like?"
    assert done["llm_calls"] == MAX_STEPS + 1


def test_provider_errors_become_friendly_messages():
    import httpx
    import openai

    from app.routers.chat import BUSY, FAILED, UNREACHABLE, friendly_error

    req = httpx.Request("POST", "http://llm/chat/completions")
    quota = openai.RateLimitError(
        "Error code: 429 quota exceeded", response=httpx.Response(429, request=req), body={"quota": "free_tier"}
    )
    down = openai.APIConnectionError(request=req)
    assert friendly_error(quota) == {"type": "error", "code": "busy", "message": BUSY}
    assert friendly_error(down)["message"] == UNREACHABLE
    assert friendly_error(ValueError("boom"))["message"] == FAILED
    assert "429" not in BUSY and "quota" not in BUSY.lower()  # no technical words for users


def test_chat_without_llm_key_is_friendly(client, monkeypatch):
    from app.routers.chat import RESTING

    monkeypatch.delenv("LLM_API_KEY", raising=False)
    token = eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    r = client.post("/api/chat", json={"message": "hi"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 503 and r.json()["detail"] == RESTING


def test_daily_quota_says_when_genie_is_back():
    from datetime import UTC, datetime

    import httpx
    import openai

    from app.routers.chat import friendly_error, reopens_at

    req = httpx.Request("POST", "http://llm/chat/completions")
    body = [
        {
            "error": {
                "code": 429,
                "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}],
            }
        }
    ]
    daily = openai.RateLimitError("Error code: 429", response=httpx.Response(429, request=req), body=body)
    event = friendly_error(daily)
    assert event["code"] == "closed" and f"{reopens_at()} IST" in event["message"]
    # Midnight Pacific is 1:30 PM in India in winter (PST) and 12:30 PM in summer (PDT).
    # 12:30 PM in India, before the reset: back today.
    assert reopens_at(datetime(2026, 12, 22, 7, 0, tzinfo=UTC)) == "today at 1:30 PM"
    # 1:35 PM in India, just after the reset: the next one is tomorrow.
    assert reopens_at(datetime(2026, 12, 22, 8, 5, tzinfo=UTC)) == "tomorrow at 1:30 PM"
    # 10 PM in India: still tomorrow.
    assert reopens_at(datetime(2026, 12, 22, 16, 30, tzinfo=UTC)) == "tomorrow at 1:30 PM"
    # 9 AM in India the next morning: back today.
    assert reopens_at(datetime(2026, 12, 23, 3, 30, tzinfo=UTC)) == "today at 1:30 PM"
    # US summer time moves it to 12:30 PM in India.
    assert reopens_at(datetime(2026, 7, 1, 3, 0, tzinfo=UTC)) == "today at 12:30 PM"


def test_cut_off_reply_is_asked_again(client):
    """Live chat once showed just "Ah, I see! However, your profile" and stopped."""
    from app.agent.genie import CUT_OFF_NUDGE

    token = eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    full = "Your profile is vegetarian, so chicken is off the menu. Want paneer tikka instead?"
    llm = FakeLLM(["Ah, I see! However, your profile", full])
    events = turn(token, "i want to eat chicken", llm)
    done = next(e for e in events if e["type"] == "done")
    assert done["reply"] == full
    assert any(e["type"] == "text_reset" for e in events)
    assert llm.seen[1][-1] == {"role": "system", "content": CUT_OFF_NUDGE}


def test_reply_that_narrates_reasoning_is_asked_again(client):
    from app.agent.genie import THINKING_NUDGE

    token = eval_token(client, diet="veg", allergens=[], city="Bengaluru")
    leaked = "The user profile indicates a strict veg diet. I will inform them. Chicken isn't available!"
    clean = "Chicken isn't available on your veg profile. Shall I find you a paneer dish?"
    llm = FakeLLM([leaked, clean])
    done = next(e for e in turn(token, "i want to eat chicken", llm) if e["type"] == "done")
    assert done["reply"] == clean
    assert llm.seen[1][-1]["content"] == THINKING_NUDGE


def test_finished_replies_are_not_retried():
    from app.agent.genie import _retry_nudge

    for ok in [
        "Want paneer tikka instead?",
        "Added 2 x Veg Biryani. Total: Rs 440",
        "Order placed! 🎉",
        "Here you go:\n- Paneer Tikka (Rs 220)",
        "Your order is on its way 🛵",
    ]:
        assert _retry_nudge(ok, "stop") is None, ok
    assert _retry_nudge("Here are three options for", "stop") is not None
    assert _retry_nudge("All set.", "length") is not None


# --- Strict consent (review feedback) ---------------------------------------------------

REVIEW_CASES = [
    # (what the user says after seeing a preview, is it consent to place the order?)
    ("Yes", True),
    ("Yes, make it two", False),
    ("Okay, remove the dessert", False),
    ("Sure, show me cheaper options", False),
    ("Perfect, what is the delivery time?", False),
    ("Yes, add a coke", False),
    ("Haan, quantity do kar do", False),
]


def test_review_cases_only_a_plain_yes_is_consent():
    for message, consent in REVIEW_CASES:
        assert is_affirmative(message) is consent, message


def test_strict_affirmative_examples():
    for yes in [
        "yes",
        "Yes!",
        "YES PLEASE",
        "yes, place it",
        "ok go ahead",
        "Okay 👍",
        "sure thanks",
        "confirm",
        "haan",
        "haan ji",
        "Haan, order kar do",
        "theek hai",
        "हाँ",
        "जी हाँ, ऑर्डर कर दो",
        "that's right",
        "yep, do it please",
    ]:
        assert is_affirmative(yes), yes
    for no in [
        "",
        "no",
        "nope",
        "yes but make it two",
        "wait",
        "ok wait",
        "maybe",
        "yes?",
        "ok, and a coke",
        "yes 2",
        "yes, deliver at 8 pm",
        "haan par paneer wala",
        "nahi",
        "cancel it",
        "yes no",
        "sure, which is cheaper",
        "ok remove naan",
        "yes the second one",
    ]:
        assert not is_affirmative(no), no


def _preview_then(token, reply, steps_after):
    """Turn 1: add a dosa and preview. Turn 2: the user's reply, with the model's scripted steps."""
    llm = FakeLLM(
        [[("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})], "1 x Masala Dosa, Rs 343. Place it?"]
        + steps_after
    )
    sid = turn(token, "a masala dosa", llm)[0]["session_id"]
    return turn(token, reply, llm, sid), llm, sid


def test_review_cases_never_place_an_order_even_if_the_model_tries(client):
    """For every non-consent reply, a model that jumps straight to place_order is blocked."""
    for message, consent in REVIEW_CASES:
        if consent:
            continue
        token = eval_token(client, diet="nonveg")
        events, _, _ = _preview_then(token, message, [[("place_order", {"confirmation_id": "{cid}"})], "Okay."])
        assert not any(r["ok"] for r in results(events, "place_order")), message
        assert orders_of(token) == 0, message


def test_cart_change_then_yes_needs_a_new_preview(client):
    """'Yes, add one more': the change voids the old preview; the next plain 'yes' to the
    *old* preview can't place the order, only a yes to the new preview can."""
    token = eval_token(client, diet="nonveg")
    events, llm, sid = _preview_then(
        token,
        "Yes, add one more",  # a change the model handles ("make it two" is a code shortcut, tested below)
        [
            [("update_cart_item", {"dish_id": "D0001", "quantity": 2})],
            [("place_order", {"confirmation_id": "{cid}"})],  # model tries to reuse the old preview
            "Updated to 2. Shall I preview it?",
        ],
    )
    assert results(events, "update_cart_item")[0]["ok"]
    assert not results(events, "place_order")[0]["ok"]
    assert orders_of(token) == 0

    llm.steps += [[("place_order", {"confirmation_id": "{cid}"})], "Hmm."]
    stale = turn(token, "yes", llm, sid)  # yes, but no preview of the changed cart was shown
    assert not results(stale, "place_order")[0]["ok"]
    assert orders_of(token) == 0

    llm.steps += [[("preview_order", {})], "2 x Masala Dosa, Rs 686. Place it?"]
    turn(token, "show me the new total", llm, sid)
    llm.steps += [[("place_order", {"confirmation_id": "{cid}"})], "Placed!"]
    placed = turn(token, "Yes", llm, sid)
    assert results(placed, "place_order")[0]["ok"]
    assert orders_of(token) == 1


# --- Duplicate orders ---------------------------------------------------------------------


def _race_setup(tmp_path):
    """A file database (real concurrent connections, unlike the shared in-memory one) with one
    user whose cart holds a dosa."""
    from sqlalchemy.orm import sessionmaker

    from app.db import Base, make_engine
    from app.seed import seed
    from app.services.cart import add_to_cart

    engine = make_engine(f"sqlite:///{tmp_path / 'race.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        seed(db)
        user = User(email="race@example.com", city="Bengaluru", lat=12.97, lng=77.59, diet="nonveg", allergens=[])
        db.add(user)
        db.commit()
        add_to_cart(db, user, "D0001")
        return engine, Session, user.id


def test_simultaneous_yeses_place_exactly_one_order(tmp_path):
    import threading

    from app.errors import DomainError
    from app.services.orders import place_order, preview_order

    engine, Session, user_id = _race_setup(tmp_path)
    with Session() as db:
        cid = preview_order(db, db.get(User, user_id)).confirmation_id

    start = threading.Barrier(6)
    outcomes: list[str] = []

    def confirm():
        with Session() as db:
            start.wait()
            try:
                place_order(db, db.get(User, user_id), cid)
                outcomes.append("placed")
            except DomainError as e:
                outcomes.append(e.code)

    threads = [threading.Thread(target=confirm) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert outcomes.count("placed") == 1, outcomes
    assert set(outcomes) <= {"placed", "CONFIRMATION_USED", "CART_CHANGED"}, outcomes
    with Session() as db:
        assert db.query(Order).filter(Order.user_id == user_id).count() == 1
    engine.dispose()


def test_only_the_newest_preview_can_be_placed(tmp_path):
    from app.errors import DomainError
    from app.services.orders import place_order, preview_order

    engine, Session, user_id = _race_setup(tmp_path)
    with Session() as db:
        user = db.get(User, user_id)
        old = preview_order(db, user).confirmation_id
        new = preview_order(db, user).confirmation_id
        try:
            place_order(db, user, old)
            raise AssertionError("an older preview was accepted")
        except DomainError as e:
            assert e.code == "CONFIRMATION_SUPERSEDED"
        assert place_order(db, user, new).status == "PLACED"
        try:
            place_order(db, user, new)
            raise AssertionError("the same confirmation placed twice")
        except DomainError as e:
            assert e.code == "CONFIRMATION_USED"
    engine.dispose()


# --- Shortcuts (no LLM call) ------------------------------------------------------------------


def test_quantity_requests_are_recognised():
    from app.agent.shortcuts import quantity_request

    cases = {
        "make it two": 2, "Yes, make it two": 2, "make it 3 please": 3, "Haan, quantity do kar do": 2,
        "change it to four": 4, "ok make that 2": 2, "quantity 5": 5,
        "make it spicy": None, "two biryanis": None, "make it 50": None, "make it two and add a coke": None,
    }  # fmt: skip
    for message, qty in cases.items():
        assert quantity_request(message) == qty, message


def test_make_it_two_updates_and_previews_without_the_model(client):
    token = eval_token(client, diet="nonveg")
    events, llm, sid = _preview_then(token, "Yes, make it two", [])  # no scripted model steps needed
    assert results(events, "update_cart_item")[0]["ok"] and results(events, "preview_order")[0]["ok"]
    assert not results(events, "place_order") and orders_of(token) == 0
    done = events[-1]
    assert done["llm_calls"] == 0 and done["timings"]["shortcut"]
    assert done["can_confirm"]
    assert "2 x Mysore Masala Dosa" in done["reply"] and "above your usual budget of Rs 500" in done["reply"]
    assert done["reply"].endswith("Shall I place it anyway, or would you like to change it?")

    placed = turn(token, "yes", llm, sid)  # a yes to the new preview places the new quantity
    assert results(placed, "place_order")[0]["ok"]
    assert results(placed, "place_order")[0]["data"]["items"][0]["quantity"] == 2


def test_make_it_two_with_several_dishes_goes_to_the_model(client):
    token = eval_token(client, diet="nonveg")
    llm = FakeLLM(
        [
            [("add_to_cart", {"dish_id": "D0001"}), ("add_to_cart", {"dish_id": "D0002"}), ("preview_order", {})],
            "Two dishes. Place it?",
            "Which dish should I make two of?",
        ]
    )
    sid = turn(token, "dosa and something else", llm)[0]["session_id"]
    done = turn(token, "make it two", llm, sid)[-1]
    assert done["reply"] == "Which dish should I make two of?" and done["llm_calls"] == 1


def test_high_value_yes_shortcut_asks_again_then_places(client):
    token = eval_token(client, diet="nonveg")
    llm = FakeLLM(
        [[("add_to_cart", {"dish_id": "D0001", "quantity": 10}), ("preview_order", {})], "Rs 3,430. Place it?"]
    )
    sid = turn(token, "10 dosas", llm)[0]["session_id"]
    first = turn(token, "yes", llm, sid)
    assert "Rs 3,430" in first[-1]["reply"] and orders_of(token) == 0
    second = turn(token, "yes", llm, sid)
    assert results(second, "place_order")[0]["ok"] and orders_of(token) == 1


def test_turn_reports_timings(client):
    token = eval_token(client, diet="nonveg")
    llm = FakeLLM([[("search_restaurants", {"query": "dosa"})], "Found some dosas. Which one?"])
    events = turn(token, "dosa", llm)
    assert events[1] == {"type": "status", "text": "Thinking…"}  # first feedback comes first
    timings = events[-1]["timings"]
    assert set(timings) == {"first_token_ms", "llm_ms", "tools_ms", "db_ms", "db_queries", "shortcut"}
    assert timings["db_queries"] > 0 and timings["first_token_ms"] is not None and not timings["shortcut"]


def test_rate_limit_is_not_retried_a_second_time():
    """A 429 used to trigger a second call without stream_options, doubling the wait."""
    import httpx
    import openai

    from app.agent.genie import _stream_completion

    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        req = httpx.Request("POST", "http://llm")
        raise openai.RateLimitError("429", response=httpx.Response(429, request=req), body=None)

    llm = NS(chat=NS(completions=NS(create=create)))

    async def go():
        async for _ in _stream_completion(llm, CONFIG, [{"role": "user", "content": "hi"}], []):
            pass

    try:
        asyncio.run(go())
        raise AssertionError("expected a RateLimitError")
    except openai.RateLimitError:
        pass
    assert len(calls) == 1


def test_real_client_can_be_built():
    """The fake LLM in these tests skips make_client; build the real one so a bad option fails here."""
    from app.agent.llm import LLMConfig, make_client

    client = make_client(LLMConfig("http://127.0.0.1:9/v1", "x", "m", 0, 0))
    assert client.timeout == 30 and client.max_retries == 3


def test_yes_to_a_different_question_does_not_place_the_order(client):
    """After a preview, Genie asks something else ("want me to swap it?"); "yes" answers that,
    so the code shortcut must not place the old preview: the model decides."""
    token = eval_token(client, diet="nonveg")
    llm = FakeLLM(
        [
            [("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})],
            "1 x Masala Dosa, Rs 343. Shall I place this order?",
            "It's quite spicy (4/5). Want me to swap it for a milder dosa?",
            "Sure, which one would you like instead?",
        ]
    )
    sid = turn(token, "a masala dosa", llm)[0]["session_id"]
    turn(token, "is it spicy?", llm, sid)
    events = turn(token, "yes", llm, sid)
    assert not results(events, "place_order") and orders_of(token) == 0
    assert events[-1]["llm_calls"] == 1 and not events[-1]["timings"]["shortcut"]


def test_card_add_adds_that_dish_and_previews_without_the_model(client):
    token = eval_token(client, diet="nonveg")
    events = turn(token, "Add 2 × Mysore Masala Dosa from Chaat Hub 1 [D0001]", FakeLLM([]))
    assert results(events, "add_to_cart")[0]["ok"] and results(events, "preview_order")[0]["ok"]
    done = events[-1]
    assert done["llm_calls"] == 0 and done["reply"].startswith("Added to your cart: 2 x Mysore Masala Dosa")
    assert all("ms" in e for e in events if e["type"] == "tool_result")


def test_shortcut_parsers():
    from app.agent.shortcuts import asked_to_place, card_add_request

    assert card_add_request("Add 1 × Pani Puri (Regular) from Urban Junction 109 [D1234]") == (1, "D1234")
    assert card_add_request("add 3 x Dosa [d0001]") == (3, "D0001")
    assert card_add_request("Add a dosa") is None and card_add_request("Add 50 × X [D0001]") is None
    assert asked_to_place("Total Rs 343. Shall I place this order?")
    assert asked_to_place("Order kar doon? Rs 343 total.")
    assert not asked_to_place("Want me to swap it for something milder?")
    assert not asked_to_place("Your order is placed.")


def test_a_yes_only_confirms_the_preview_in_genies_last_reply(client):
    """Live review: after a refused change, an old "Yes, place it" button further up the chat
    contradicted Genie's reply. Consent now only counts for the preview the last reply was about."""
    token = eval_token(client, diet="nonveg")
    place = [("place_order", {"confirmation_id": "{cid}"})]
    events, llm, sid = _preview_then(token, "how spicy is it?", ["Quite mild."])
    assert not results(events, "place_order")
    llm.steps += [place, "Let me show it again first."]
    later = turn(token, "yes", llm, sid)  # "yes" to a preview two replies back
    blocked = results(later, "place_order")[0]
    assert not blocked["ok"] and "no longer the latest" in blocked["data"]
    assert orders_of(token) == 0

    llm.steps += [[("preview_order", {})], "Here it is again. Place it?", place, "Placed!"]
    turn(token, "show it again", llm, sid)
    placed = turn(token, "yes", llm, sid)  # a yes right after a fresh preview works
    assert results(placed, "place_order")[0]["ok"] and orders_of(token) == 1


def test_vague_openers_ask_once_without_guessing(client):
    from tests.conftest import auth

    for message in ("something nice", "Please suggest something good!", "Surprise me", "Kuch accha batao"):
        token = eval_token(client)
        llm = FakeLLM(["How about Paneer Butter Masala?"])
        events = turn(token, message, llm)
        done = events[-1]
        assert done["reply"].count("?") == 1
        assert done["llm_calls"] == done["tool_calls"] == 0
        assert client.get("/api/cart", headers=auth(token)).json()["items"] == []
        assert not orders_of(token)


def test_specific_preferences_still_reach_model(client):
    for message in ("something spicy", "surprise me under Rs 300", "something nice with paneer"):
        llm = FakeLLM(["I can look for that."])
        assert turn(eval_token(client), message, llm)[-1]["llm_calls"] == 1


def test_quantity_without_a_dish_asks_before_acting(client):
    token = eval_token(client)
    events = turn(token, "make it two", FakeLLM(["Two portions of dosa?"]))
    assert results(events, "view_cart")[0]["ok"]
    assert events[-1]["llm_calls"] == 0
    assert events[-1]["reply"].count("?") == 1
    assert not results(events, "add_to_cart")


def test_replace_is_not_a_placement_question():
    from app.agent.shortcuts import asked_to_place

    assert not asked_to_place("Would you like to replace the dosa?")
    assert not asked_to_place("I couldn't place the order. Want to edit the cart?")
    assert asked_to_place("Total Rs 343. Shall I place it?")


def test_yes_to_replacement_cannot_place_a_preview_from_the_same_reply(client):
    token = eval_token(client)
    llm = FakeLLM([
        [("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {})],
        "This dosa costs Rs 343. Would you like to replace it?",
        [("place_order", {"confirmation_id": "{cid}"})],
        "Which dish would you prefer?",
    ])
    first = turn(token, "masala dosa", llm)
    assert not first[-1]["can_confirm"]
    events = turn(token, "yes", llm, first[0]["session_id"])
    assert not results(events, "place_order")[0]["ok"]
    assert not orders_of(token)
