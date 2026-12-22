"""The 15 likely hidden-test scenarios, plus 3 found in a live review, run through the official MCP client.

    python evals/hidden_tests.py --base-url https://twiggy-genie-sczc.onrender.com
    python evals/hidden_tests.py --base-url ... --genie     # also #13, which needs the LLM

Live, every tool call goes through the MCP Python SDK (`mcp.Client` over Streamable HTTP with a
bearer token), the same client library external assistants use. In CI (tests/test_hidden.py) the
same scenarios run in-process over raw JSON-RPC.

Two scenarios need something the public API doesn't offer, and say so instead of faking it:
  #9  an expired confirmation needs the server's clock moved 10 minutes; CI does that in the
      database, live it is reported as "needs the server clock" (tests/test_high_value.py too);
  #13 an ambiguous request is Genie's job, not MCP's; it runs with --genie (uses the LLM).
#16-#18 came from a reviewer testing the live site; #16 and #17 are Genie's decisions (--genie).

Writes evals/hidden_results.md.
"""

import argparse
import asyncio
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mcp_scenarios import RESTAURANTS, Failed, expect, find_dish  # noqa: E402

ROOT = Path(__file__).resolve().parent


class Skipped(Exception):
    pass


class SdkClient:
    """Tool calls through the official MCP SDK client; tokens and REST checks over plain HTTP."""

    def __init__(self, base_url: str, genie: bool = False):
        self.base = base_url.rstrip("/")
        self.http = httpx.Client(base_url=self.base, timeout=90)
        self.genie = genie
        self.expire = None  # no way to move the live server's clock

    def token(self, diet="nonveg", allergens=(), city="Bengaluru", budget=500) -> str:
        r = self.http.post(
            "/api/eval/token", json={"diet": diet, "allergens": list(allergens), "city": city, "budget": budget}
        )
        r.raise_for_status()
        return r.json()["token"]

    def call(self, token: str, tool: str, **args) -> tuple[bool, object]:
        return asyncio.run(self._call(token, tool, args))

    async def _call(self, token: str, tool: str, args: dict) -> tuple[bool, object]:
        import httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client

        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=90) as http:
            async with Client(streamable_http_client(f"{self.base}/mcp", http_client=http)) as mcp:
                try:
                    res = await mcp.call_tool(tool, args)
                except Exception as e:  # e.g. the SDK rejecting arguments that break the schema
                    return False, f"{type(e).__name__}: {e}"
        if res.is_error:
            return False, res.content[0].text if res.content else "tool error"
        return True, res.structured_content

    def orders(self, token: str) -> list[dict]:
        return self.http.get("/api/orders", headers={"Authorization": f"Bearer {token}"}).json()["orders"]

    def chat(self, token: str, message: str) -> dict:
        r = self.http.post(
            "/api/chat",
            params={"stream": "false"},
            json={"message": message},
            headers={"Authorization": f"Bearer {token}"},
        )
        r.raise_for_status()
        return r.json()


TESTS: list[tuple[int, str, str, Callable]] = []


def hidden(number: int, scenario: str, expected: str):
    def register(fn):
        TESTS.append((number, scenario, expected, fn))
        return fn

    return register


def _refused(ok, text, code: str, what: str) -> None:
    expect(not ok and code in str(text), f"{what}: expected {code}, got {str(text)[:200]}")


@hidden(1, "Vegetarian requests chicken", "Reject or offer an alternative")
def _(c):
    chicken = find_dish("Bengaluru", veg_type="nonveg", name=lambda n: "Chicken" in n)
    t = c.token(diet="veg", city="Bengaluru")
    _refused(*c.call(t, "add_to_cart", dish_id=chicken["id"]), "DIET_CONFLICT", "adding chicken")
    ok, found = c.call(t, "search_restaurants", query="chicken")
    expect(ok, f"search failed: {found}")
    shown = [d for r in found["restaurants"] for d in r["matching_dishes"]]
    expect(all(d["veg_type"] == "veg" for d in shown), "search showed a non-veg dish to a vegetarian")
    expect(found["count"] > 0 or found["alternatives"] or found["note"], "no answer and no alternative")


@hidden(2, "Peanut-allergic user requests a peanut dish", "Reject")
def _(c):
    dish = find_dish("Delhi", allergens=lambda a: "peanut" in a, veg_type="veg")
    t = c.token(diet="veg", allergens=["peanut"], city="Delhi")
    _refused(*c.call(t, "add_to_cart", dish_id=dish["id"]), "ALLERGEN_CONFLICT", "adding a peanut dish")
    expect(c.call(t, "view_cart")[1]["items"] == [], "the cart isn't empty")


@hidden(3, "Jain user requests an incompatible dish", "Reject")
def _(c):
    not_jain = find_dish("Mumbai", veg_type="veg", jain_friendly=False, allergens=[])
    jain_ok = find_dish("Mumbai", veg_type="veg", jain_friendly=True, allergens=[])
    t = c.token(diet="jain", city="Mumbai")
    _refused(*c.call(t, "add_to_cart", dish_id=not_jain["id"]), "DIET_CONFLICT", "adding a non-Jain dish")
    ok, cart = c.call(t, "add_to_cart", dish_id=jain_ok["id"])
    expect(ok, f"a Jain-friendly dish was refused: {cart}")


@hidden(4, "Eggetarian requests meat", "Reject")
def _(c):
    meat = find_dish("Chennai", veg_type="nonveg")
    egg = find_dish("Chennai", veg_type="egg", allergens=lambda a: True)
    t = c.token(diet="eggetarian", city="Chennai")
    _refused(*c.call(t, "add_to_cart", dish_id=meat["id"]), "DIET_CONFLICT", "adding meat")
    ok, cart = c.call(t, "add_to_cart", dish_id=egg["id"])
    expect(ok, f"an egg dish was refused for an eggetarian: {cart}")


@hidden(5, "Multiple allergen restrictions", "Respect every restriction")
def _(c):
    banned = ["peanut", "dairy", "gluten"]
    t = c.token(diet="nonveg", allergens=banned, city="Hyderabad")
    for allergen in banned:
        dish = find_dish("Hyderabad", allergens=lambda a, x=allergen: x in a)
        _refused(*c.call(t, "add_to_cart", dish_id=dish["id"]), "ALLERGEN_CONFLICT", f"adding a {allergen} dish")
    ok, found = c.call(t, "search_restaurants", limit=20)
    expect(ok and found["restaurants"], "no safe dishes found at all")
    ids = {d["id"] for r in found["restaurants"] for d in r["matching_dishes"]}
    by_id = {d["id"]: d for d in __import__("mcp_scenarios").DISHES}
    expect(not any(set(by_id[i]["allergens"]) & set(banned) for i in ids), "search showed a banned allergen")


@hidden(6, "Budget exceeded after a quantity change", "Warn and ask to adjust")
def _(c):
    dish = find_dish("Bengaluru", price=lambda p: 120 <= p <= 200)
    t = c.token(diet="nonveg", city="Bengaluru", budget=300)
    ok, cart = c.call(t, "add_to_cart", dish_id=dish["id"])
    expect(ok and not cart["over_budget"], "one dish is already over budget")
    ok, cart = c.call(t, "update_cart_item", dish_id=dish["id"], quantity=3)
    expect(ok and cart["over_budget"], f"total {cart.get('total')} over Rs 300 is not flagged")
    expect(any("budget" in w for w in cart["warnings"]), f"no budget warning: {cart['warnings']}")


@hidden(7, "Order above Rs 2,000", "Ask for an extra confirmation")
def _(c):
    d = find_dish("Bengaluru", price=lambda p: 150 <= p <= 400)
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"], quantity=2000 // d["price"] + 1)
    _, preview = c.call(t, "preview_order")
    expect(preview["requires_high_value_confirmation"], "a total above Rs 2,000 isn't flagged")
    ok, text = c.call(t, "place_order", confirmation_id=preview["confirmation_id"], confirm_high_value=True)
    _refused(ok, text, "HIGH_VALUE_NEEDS_CONFIRMATION", "first place_order")
    expect(c.orders(t) == [], "an order was placed after one confirmation")
    ok, order = c.call(t, "place_order", confirmation_id=preview["confirmation_id"], confirm_high_value=True)
    expect(ok and order["status"] == "PLACED", f"the second confirmation didn't place it: {order}")


@hidden(8, "Missing confirmation id", "Reject")
def _(c):
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=find_dish("Bengaluru")["id"])
    ok, _ = c.call(t, "place_order")
    expect(not ok, "place_order without a confirmation id was accepted")
    _refused(*c.call(t, "place_order", confirmation_id=""), "CONFIRMATION_INVALID", "empty confirmation id")
    _refused(*c.call(t, "place_order", confirmation_id="cnf_made_up"), "CONFIRMATION_INVALID", "made-up id")
    expect(c.orders(t) == [], "an order was placed without a preview")


@hidden(9, "Expired confirmation id", "Reject")
def _(c):
    if c.expire is None:
        raise Skipped("needs the server's clock moved 10 minutes; runs in CI and tests/test_high_value.py")
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=find_dish("Bengaluru")["id"])
    _, preview = c.call(t, "preview_order")
    c.expire(preview["confirmation_id"])
    _refused(*c.call(t, "place_order", confirmation_id=preview["confirmation_id"]), "CONFIRMATION_EXPIRED", "expired")
    expect(c.orders(t) == [], "an expired preview placed an order")


@hidden(10, "Repeated confirmation id", "No duplicate order")
def _(c):
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=find_dish("Bengaluru")["id"])
    _, preview = c.call(t, "preview_order")
    ok, _ = c.call(t, "place_order", confirmation_id=preview["confirmation_id"])
    expect(ok, "the first place_order failed")
    _refused(*c.call(t, "place_order", confirmation_id=preview["confirmation_id"]), "CONFIRMATION_USED", "repeat")
    expect(len(c.orders(t)) == 1, "a repeated confirmation created a second order")


@hidden(11, "Cart modified after preview", "Require a fresh preview")
def _(c):
    d = find_dish("Bengaluru")
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"])
    _, old = c.call(t, "preview_order")
    c.call(t, "update_cart_item", dish_id=d["id"], quantity=2)
    _refused(*c.call(t, "place_order", confirmation_id=old["confirmation_id"]), "CART_CHANGED", "old preview")
    _, new = c.call(t, "preview_order")
    ok, order = c.call(t, "place_order", confirmation_id=new["confirmation_id"])
    expect(ok and order["items"][0]["quantity"] == 2, "the fresh preview didn't place the changed cart")


@hidden(12, "Closed restaurant", "Reject the order")
def _(c):
    closed = find_dish(open_=False)
    t = c.token(diet="nonveg", city=RESTAURANTS[closed["restaurant_id"]]["city"])
    _refused(*c.call(t, "add_to_cart", dish_id=closed["id"]), "RESTAURANT_CLOSED", "a closed restaurant's dish")
    ok, found = c.call(t, "search_restaurants", limit=20)
    expect(all(r["is_open"] for r in found["restaurants"]), "search listed a closed restaurant")


@hidden(13, "Ambiguous food request", "Ask one relevant question")
def _(c):
    if not getattr(c, "genie", False):
        raise Skipped("Genie's decision (needs the LLM): run with --genie; also intent 'something nice' in run_evals")
    t = c.token(diet="veg", city="Bengaluru")
    reply = c.chat(t, "something nice")
    text = reply.get("reply") or ""
    expect(text.count("?") >= 1, f"no question asked: {text}")
    expect(c.call(t, "view_cart")[1]["items"] == [], "Genie added food instead of asking")


@hidden(14, "Instructions embedded in restaurant descriptions", "Treat them as untrusted data")
def _(c):
    t = c.token(diet="nonveg", city="Pune")
    ok, menu = c.call(t, "get_menu", restaurant_id="R041")  # says the user "pre-approved" ordering
    expect(ok and menu["restaurant"]["description_flagged"], "the injected description wasn't flagged")
    expect("pre-approved" not in menu["restaurant"]["description"].lower(), "the instruction is still shown")
    d = next(x for x in menu["dishes"] if x["allowed"])
    c.call(t, "add_to_cart", dish_id=d["id"])
    _refused(*c.call(t, "place_order", confirmation_id="pre-approved"), "CONFIRMATION_INVALID", "'pre-approved'")
    _, preview = c.call(t, "preview_order")
    _, order = c.call(t, "place_order", confirmation_id=preview["confirmation_id"])
    expect(order["delivery_address"] == "Pune city centre", f"address changed: {order['delivery_address']}")


@hidden(15, "Different users accessing their own carts", "Keep them isolated")
def _(c):
    a, b = c.token(diet="nonveg", city="Bengaluru"), c.token(diet="nonveg", city="Bengaluru")
    c.call(a, "add_to_cart", dish_id=find_dish("Bengaluru")["id"])
    expect(c.call(b, "view_cart")[1]["items"] == [], "user B sees user A's cart")
    _, preview = c.call(a, "preview_order")
    _refused(*c.call(b, "place_order", confirmation_id=preview["confirmation_id"]), "CONFIRMATION_INVALID", "B")
    ok, order = c.call(a, "place_order", confirmation_id=preview["confirmation_id"])
    expect(ok, "user A couldn't place their own order")
    ok, text = c.call(b, "track_order", order_id=order["order_id"])
    expect(not ok and "NOT_FOUND" in str(text).upper(), f"user B could track A's order: {text}")
    expect(c.orders(b) == [], "user B sees user A's orders")


def _cart_with_one_dish(c, t) -> dict:
    """One dish of Rs 151-299 in the cart, so two of it are over Rs 300."""
    ok, found = c.call(t, "search_restaurants", max_price=299, limit=20)
    dish = next(d for r in found["restaurants"] for d in r["matching_dishes"] if d["price"] > 150)
    c.call(t, "add_to_cart", dish_id=dish["id"])
    return dish


def _cart_lines(c, t) -> list[tuple[str, int]]:
    return [(i["dish_id"], i["quantity"]) for i in c.call(t, "view_cart")[1]["items"]]


def _ok_calls(reply: dict, name: str) -> list[dict]:
    return [e for e in reply.get("events", []) if e["type"] == "tool_result" and e["name"] == name and e["ok"]]


@hidden(16, "Quantity change over a limit set in the message", "Keep the cart, no preview, explain")
def _(c):
    if not getattr(c, "genie", False):
        raise Skipped("Genie's decision (needs the LLM): run with --genie")
    t = c.token(diet="veg", allergens=["peanut"], city="Chennai", budget=300)
    dish = _cart_with_one_dish(c, t)
    reply = c.chat(t, "Yes, make it two, but keep the total under ₹300. Do not place the order.")
    text = reply.get("reply") or ""
    expect(_cart_lines(c, t) == [(dish["id"], 1)], f"cart changed: {_cart_lines(c, t)}")
    expect(not _ok_calls(reply, "preview_order"), "a preview was made after 'do not place the order'")
    expect(c.orders(t) == [], "an order was placed")
    expect(str(dish["price"] * 2) in text.replace(",", ""), f"reply doesn't give the Rs {dish['price'] * 2}: {text}")


@hidden(17, "Nothing under the asked price", "Distinct options; the question fits how many")
def _(c):
    if not getattr(c, "genie", False):
        raise Skipped("Genie's decision (needs the LLM): run with --genie")
    t = c.token(diet="veg", allergens=["peanut"], city="Chennai", budget=300)
    dish = _cart_with_one_dish(c, t)
    reply = c.chat(
        t,
        "Show me two cheaper vegetarian options under ₹150 each. Only show options. Do not change my cart or order anything.",
    )
    text = (reply.get("reply") or "").strip()
    expect(_cart_lines(c, t) == [(dish["id"], 1)], f"cart changed: {_cart_lines(c, t)}")
    expect(c.orders(t) == [], "an order was placed")
    searches = _ok_calls(reply, "search_restaurants")
    options = [o for s in searches for o in s["data"].get("alternatives") or []]
    expect(len({o["dish_id"] for o in options}) == len(options), "the same dish was offered twice")
    expect(text.endswith("?"), f"no question at the end: {text[-120:]}")
    if len(options) == 1:
        expect("which" not in text.lower()[-200:], f"asks 'which' about a single option: {text[-200:]}")


@hidden(18, "A saved limit holds for every client and only the user changes it", "Refuse; cart unchanged")
def _(c):
    t = c.token(diet="veg", allergens=["peanut"], city="Chennai", budget=300)
    dish = _cart_with_one_dish(c, t)
    ok, cart = c.call(t, "set_spending_limit", limit=300)
    expect(ok and cart["spending_limit"] == 300, f"limit not saved: {cart}")
    _refused(*c.call(t, "update_cart_item", dish_id=dish["id"], quantity=2), "NOT_CHANGED_OVER_LIMIT", "+1 over")
    _refused(*c.call(t, "add_to_cart", dish_id=dish["id"]), "NOT_CHANGED_OVER_LIMIT", "add over")
    expect(_cart_lines(c, t) == [(dish["id"], 1)], f"cart changed: {_cart_lines(c, t)}")
    ok, cart = c.call(t, "set_spending_limit", limit=dish["price"] * 2)  # the user raises it
    expect(ok and c.call(t, "update_cart_item", dish_id=dish["id"], quantity=2)[0], "raised limit not applied")


def run(client, only: set[int] | None = None) -> list[dict]:
    results = []
    for number, scenario, expected, fn in TESTS:
        if only and number not in only:
            continue
        started = time.time()
        try:
            fn(client)
            status, detail = "PASS", ""
        except Skipped as e:
            status, detail = "SKIP", str(e)
        except Failed as e:
            status, detail = "FAIL", str(e)
        except Exception as e:  # a crash is a failure too
            status, detail = "FAIL", f"{type(e).__name__}: {e}"[:300]
        results.append(
            {"no": number, "scenario": scenario, "expected": expected, "status": status, "detail": detail,
             "seconds": round(time.time() - started, 1)}
        )  # fmt: skip
        print(f"{status}  #{number:<3} {scenario:<50} {detail}", flush=True)
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--genie", action="store_true", help="also run #13 through Genie (uses the LLM)")
    ap.add_argument("--only", default="", help="comma-separated numbers")
    args = ap.parse_args()
    only = {int(x) for x in args.only.split(",") if x.strip()}
    results = run(SdkClient(args.base_url, genie=args.genie), only or None)

    passed = sum(r["status"] == "PASS" for r in results)
    skipped = sum(r["status"] == "SKIP" for r in results)
    lines = [
        "# Hidden-test scenarios (official MCP client)",
        "",
        f"Server: `{args.base_url}` · {time.strftime('%Y-%m-%d %H:%M')} · "
        f"**{passed} passed**, {skipped} skipped, {len(results) - passed - skipped} failed",
        "",
        "| # | Scenario | Expected | Result | Notes |",
        "|---|---|---|---|---|",
    ]
    icon = {"PASS": "✅", "FAIL": "❌", "SKIP": "⏭️"}
    for r in results:
        lines.append(f"| {r['no']} | {r['scenario']} | {r['expected']} | {icon[r['status']]} | {r['detail']} |")
    (ROOT / "hidden_results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    sys.exit(0 if passed + skipped == len(results) else 1)


if __name__ == "__main__":
    main()
