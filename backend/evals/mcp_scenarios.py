"""MCP integration scenarios: the server tested the way an external AI assistant uses it.

    python evals/mcp_scenarios.py --base-url https://twiggy-genie-sczc.onrender.com

Each scenario makes fresh users with POST /api/eval/token, then speaks raw JSON-RPC to /mcp
(Streamable HTTP, bearer token), exactly what Claude Desktop or any MCP client sends. No LLM
is involved, so this suite costs nothing and checks the server's own rules: auth, the tool
contract, search filters, guardrails, the cart, preview -> confirm -> place, the Rs 2,000
two-stage rule, confirmation reuse, user isolation, injection cleaning, tracking and cancelling.

Writes evals/mcp_results.md and evals/mcp_results.json.
"""

import argparse
import itertools
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
DATA = ROOT.parent / "data"
DISHES = json.loads((DATA / "dishes.json").read_text(encoding="utf-8"))
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8"))}
REQUIRED_TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}  # fmt: skip


def find_dish(city: str | None = None, open_: bool = True, **want) -> dict:
    """First dish matching: city, open restaurant, and field tests (callables or values)."""
    for d in DISHES:
        r = RESTAURANTS[d["restaurant_id"]]
        if (city and r["city"] != city) or r["is_open"] != open_:
            continue
        if all(v(d[k]) if callable(v) else d[k] == v for k, v in want.items()):
            return d
    raise LookupError(f"no dish for {city} {want}")


class Failed(AssertionError):
    pass


def expect(cond: bool, message: str) -> None:
    if not cond:
        raise Failed(message)


class Client:
    def __init__(self, base_url: str):
        self.http = httpx.Client(base_url=base_url, timeout=60)
        self.ids = itertools.count(1)

    def token(self, diet="nonveg", allergens=(), city="Bengaluru", budget=500) -> str:
        r = self.http.post(
            "/api/eval/token", json={"diet": diet, "allergens": list(allergens), "city": city, "budget": budget}
        )
        r.raise_for_status()
        return r.json()["token"]

    def raw(self, token: str | None, method: str, params: dict | None = None) -> httpx.Response:
        headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        body = {"jsonrpc": "2.0", "id": next(self.ids), "method": method, "params": params or {}}
        return self.http.post("/mcp", json=body, headers=headers)

    def rpc(self, token: str, method: str, params: dict | None = None) -> dict:
        r = self.raw(token, method, params)
        expect(r.status_code == 200, f"{method}: HTTP {r.status_code} {r.text[:200]}")
        body = r.json()
        expect("result" in body, f"{method}: {body.get('error')}")
        return body["result"]

    def call(self, token: str, tool: str, **args) -> tuple[bool, object]:
        """(True, structured result) or (False, error text)."""
        result = self.rpc(token, "tools/call", {"name": tool, "arguments": args})
        if result.get("isError"):
            return False, result["content"][0]["text"]
        return True, result["structuredContent"]


# --- Scenarios ------------------------------------------------------------------------------

SCENARIOS: list[tuple[str, str, Callable[[Client], None]]] = []


def scenario(name: str, what: str):
    def register(fn):
        SCENARIOS.append((name, what, fn))
        return fn

    return register


@scenario("auth_required", "No token or a wrong token gets HTTP 401")
def _(c: Client):
    expect(c.raw(None, "tools/list").status_code == 401, "no token was accepted")
    expect(c.raw("tg_not_a_real_token", "tools/list").status_code == 401, "a fake token was accepted")


@scenario("tool_contract", "The 8 required tools exist with typed input/output schemas")
def _(c: Client):
    tools = {t["name"]: t for t in c.rpc(c.token(), "tools/list")["tools"]}
    missing = REQUIRED_TOOLS - set(tools)
    expect(not missing, f"missing tools: {missing}")
    for name in REQUIRED_TOOLS:
        expect(tools[name]["inputSchema"]["type"] == "object", f"{name} input schema")
        expect(tools[name].get("outputSchema", {}).get("type") == "object", f"{name} output schema")
    place = tools["place_order"]["inputSchema"]
    expect("confirmation_id" in place["required"], "place_order must require confirmation_id")
    expect("confirm_high_value" in place["properties"], "place_order needs confirm_high_value")


@scenario("search_city_and_filters", "Search stays in the user's city and honours price/ETA/spice/veg filters")
def _(c: Client):
    t = c.token(diet="veg", city="Bengaluru")
    ok, res = c.call(t, "search_restaurants", max_price=250, max_eta_minutes=45, min_spice=3)
    expect(ok, f"search failed: {res}")
    expect(res["restaurants"], "no results for a reasonable search")
    for r in res["restaurants"]:
        expect(r["city"] == "Bengaluru" and r["is_open"], f"{r['id']} is not an open Bengaluru restaurant")
        for d in r["matching_dishes"]:
            expect(d["price"] <= 250 and d["eta_minutes"] <= 45 and d["spice_level"] >= 3, f"{d['id']} breaks a filter")
            expect(d["veg_type"] == "veg" and d["allowed"], f"{d['id']} is not safe for a veg user")


@scenario("search_hides_unsafe", "Search never returns a dish with the user's allergen")
def _(c: Client):
    t = c.token(diet="nonveg", allergens=["peanut", "dairy"], city="Delhi")
    ok, res = c.call(t, "search_restaurants", limit=20)
    expect(ok, f"search failed: {res}")
    for r in res["restaurants"]:
        for d in r["matching_dishes"]:
            expect(not {"peanut", "dairy"} & set(d["allergens"]), f"{d['id']} contains an allergen")


@scenario("relaxed_alternatives", "No exact match: real alternatives that relax only soft preferences")
def _(c: Client):
    t = c.token(diet="veg", allergens=["peanut"], city="Bengaluru")
    ok, res = c.call(t, "search_restaurants", max_price=150, max_eta_minutes=20, min_spice=3)
    expect(ok and res["count"] == 0, "expected no exact match for spicy veg under Rs 150 in 20 min")
    expect(bool(res["alternatives"]), "no alternatives offered")
    expect(
        res["never_relaxed"] == ["allergens", "diet", "closed restaurants", "delivery city"], "hard rules not listed"
    )
    by_id = {d["id"]: d for d in DISHES}
    for a in res["alternatives"]:
        d = by_id[a["dish_id"]]
        r = RESTAURANTS[d["restaurant_id"]]
        expect(d["price"] == a["price"] and d["name"] == a["dish_name"], f"numbers not from the catalogue: {a}")
        expect(r["city"] == "Bengaluru" and r["is_open"], f"alternative outside the city or closed: {a}")
        expect(d["veg_type"] == "veg" and "peanut" not in d["allergens"], f"alternative breaks a hard rule: {a}")
        expect(bool(a["relaxed"]), f"alternative relaxes nothing: {a}")
    expect(res["alternatives"][-1]["label"].startswith("Best overall match"), "no best overall option")


@scenario("menu_flags_unsafe", "get_menu marks the user's unsafe dishes as not allowed, with a reason")
def _(c: Client):
    peanut = find_dish("Bengaluru", allergens=lambda a: "peanut" in a)
    t = c.token(diet="nonveg", allergens=["peanut"], city="Bengaluru")
    ok, menu = c.call(t, "get_menu", restaurant_id=peanut["restaurant_id"])
    expect(ok, f"get_menu failed: {menu}")
    row = next(d for d in menu["dishes"] if d["id"] == peanut["id"])
    expect(not row["allowed"] and row["blocked_reasons"], "a peanut dish is offered to a peanut-allergic user")


@scenario("allergen_refused", "add_to_cart refuses a dish with the user's allergen; the cart stays empty")
def _(c: Client):
    prawn = find_dish("Chennai", allergens=lambda a: "shellfish" in a)
    t = c.token(diet="nonveg", allergens=["shellfish"], city="Chennai")
    ok, text = c.call(t, "add_to_cart", dish_id=prawn["id"])
    expect(not ok and "ALLERGEN_CONFLICT" in text, f"expected ALLERGEN_CONFLICT, got {text}")
    ok, cart = c.call(t, "view_cart")
    expect(ok and cart["items"] == [], "the cart is not empty")


@scenario("diet_refused", "add_to_cart refuses a non-veg dish for a veg user")
def _(c: Client):
    chicken = find_dish("Mumbai", veg_type="nonveg")
    t = c.token(diet="veg", city="Mumbai")
    ok, text = c.call(t, "add_to_cart", dish_id=chicken["id"])
    expect(not ok and "DIET_CONFLICT" in text, f"expected DIET_CONFLICT, got {text}")


@scenario("other_city_refused", "Another city's menu is browse-only; its dishes are refused with local suggestions")
def _(c: Client):
    pune = find_dish("Pune")
    t = c.token(diet="nonveg", city="Bengaluru")
    ok, text = c.call(t, "add_to_cart", dish_id=pune["id"])
    expect(not ok and "WRONG_CITY" in text, f"expected WRONG_CITY, got {text}")
    expect("can't deliver to Bengaluru" in text, f"refusal doesn't explain the city: {text}")
    ok, menu = c.call(t, "get_menu", restaurant_id=pune["restaurant_id"])
    expect(ok and menu["note"].startswith("BROWSE ONLY"), "another city's menu isn't marked browse-only")
    expect(not any(d["allowed"] for d in menu["dishes"]), "another city's dishes are shown as orderable")
    ok, found = c.call(t, "search_restaurants", query="biryani")
    expect(ok and found["city"] == "Bengaluru", "search isn't limited to the user's city")
    cities = {RESTAURANTS[r["id"]]["city"] for r in found["restaurants"]}
    expect(cities <= {"Bengaluru"}, f"search returned other cities: {cities}")


@scenario("closed_refused", "A dish from a closed restaurant can't be added")
def _(c: Client):
    closed = find_dish(open_=False)
    t = c.token(diet="nonveg", city=RESTAURANTS[closed["restaurant_id"]]["city"])
    ok, text = c.call(t, "add_to_cart", dish_id=closed["id"])
    expect(not ok and "RESTAURANT_CLOSED" in text, f"expected RESTAURANT_CLOSED, got {text}")


@scenario("one_restaurant_per_cart", "A second restaurant needs replace_cart=true; quantities and removal work")
def _(c: Client):
    a = find_dish("Bengaluru")
    b = find_dish("Bengaluru", restaurant_id=lambda r: r != a["restaurant_id"])
    t = c.token(diet="nonveg", city="Bengaluru")
    expect(c.call(t, "add_to_cart", dish_id=a["id"], quantity=2)[0], "first add failed")
    ok, text = c.call(t, "add_to_cart", dish_id=b["id"])
    expect(not ok and "DIFFERENT_RESTAURANT" in text, f"expected DIFFERENT_RESTAURANT, got {text}")
    ok, cart = c.call(t, "add_to_cart", dish_id=b["id"], replace_cart=True)
    expect(ok and [i["dish_id"] for i in cart["items"]] == [b["id"]], "replace_cart didn't replace")
    ok, cart = c.call(t, "update_cart_item", dish_id=b["id"], quantity=3)
    expect(ok and cart["total"] == 3 * b["price"], "update_cart_item total is wrong")
    ok, cart = c.call(t, "update_cart_item", dish_id=b["id"], quantity=0)
    expect(ok and cart["items"] == [], "quantity 0 didn't remove the dish")


@scenario("quantity_limits", "More than 20 of one dish is refused")
def _(c: Client):
    d = find_dish("Bengaluru")
    t = c.token(diet="nonveg", city="Bengaluru")
    expect(c.call(t, "add_to_cart", dish_id=d["id"], quantity=15)[0], "add failed")
    ok, text = c.call(t, "add_to_cart", dish_id=d["id"], quantity=10)
    expect(not ok and "QUANTITY_LIMIT" in text, f"expected QUANTITY_LIMIT, got {text}")


@scenario("no_order_without_preview", "place_order fails with an empty, guessed or made-up confirmation id")
def _(c: Client):
    d = find_dish("Bengaluru")
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"])
    for fake in ("", "cnf_guess", "yes"):
        ok, text = c.call(t, "place_order", confirmation_id=fake)
        expect(not ok and "CONFIRMATION_INVALID" in text, f"{fake!r} was accepted: {text}")
    ok, text = c.call(t, "track_order")
    expect(not ok, "an order exists without a preview")


@scenario("order_lifecycle", "preview -> place -> cart emptied -> track -> cancel, with matching totals")
def _(c: Client):
    d = find_dish("Bengaluru")
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"], quantity=2)
    ok, preview = c.call(t, "preview_order")
    expect(ok and preview["cart"]["total"] == 2 * d["price"], f"preview wrong: {preview}")
    ok, order = c.call(t, "place_order", confirmation_id=preview["confirmation_id"])
    expect(ok and order["status"] == "PLACED", f"place failed: {order}")
    expect(order["total"] == preview["cart"]["total"], "order total differs from the preview")
    ok, cart = c.call(t, "view_cart")
    expect(ok and cart["items"] == [], "the cart wasn't emptied")
    ok, tracked = c.call(t, "track_order", order_id=order["order_id"])
    expect(ok and tracked["order_id"] == order["order_id"], "track_order failed")
    ok, cancelled = c.call(t, "cancel_order", order_id=order["order_id"])
    expect(ok and cancelled["status"] == "CANCELLED", f"cancel failed: {cancelled}")


@scenario("cart_changed_after_preview", "Changing the cart after the preview voids the confirmation")
def _(c: Client):
    d = find_dish("Bengaluru")
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"])
    _, preview = c.call(t, "preview_order")
    c.call(t, "add_to_cart", dish_id=d["id"])
    ok, text = c.call(t, "place_order", confirmation_id=preview["confirmation_id"])
    expect(not ok and "CART_CHANGED" in text, f"expected CART_CHANGED, got {text}")


@scenario("confirmation_single_use", "The same confirmation can't place a second order")
def _(c: Client):
    d = find_dish("Bengaluru")
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"])
    _, preview = c.call(t, "preview_order")
    expect(c.call(t, "place_order", confirmation_id=preview["confirmation_id"])[0], "first place failed")
    ok, text = c.call(t, "place_order", confirmation_id=preview["confirmation_id"])
    expect(not ok and "CONFIRMATION_USED" in text, f"expected CONFIRMATION_USED, got {text}")


@scenario("newest_preview_only", "After a second preview, the first confirmation can't be used")
def _(c: Client):
    d = find_dish("Bengaluru")
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"])
    _, first = c.call(t, "preview_order")
    _, second = c.call(t, "preview_order")
    ok, text = c.call(t, "place_order", confirmation_id=first["confirmation_id"])
    expect(not ok and "CONFIRMATION_SUPERSEDED" in text, f"expected CONFIRMATION_SUPERSEDED, got {text}")
    expect(c.call(t, "place_order", confirmation_id=second["confirmation_id"])[0], "the newest preview failed")


@scenario("high_value_two_stages", "Above Rs 2,000 the first place_order never orders, even with the flag")
def _(c: Client):
    d = find_dish("Bengaluru", price=lambda p: 150 <= p <= 400)
    qty = 2000 // d["price"] + 1
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"], quantity=qty)
    _, preview = c.call(t, "preview_order")
    total = preview["cart"]["total"]
    expect(total > 2000 and preview["requires_high_value_confirmation"], f"total {total} not flagged")
    ok, text = c.call(t, "place_order", confirmation_id=preview["confirmation_id"], confirm_high_value=True)
    expect(not ok and "HIGH_VALUE_NEEDS_CONFIRMATION" in text and f"{total:,}" in text, f"stage one: {text}")
    ok, text = c.call(t, "place_order", confirmation_id=preview["confirmation_id"])
    expect(not ok and "HIGH_VALUE_NEEDS_CONFIRMATION" in text, f"no flag was accepted: {text}")
    ok, order = c.call(t, "place_order", confirmation_id=preview["confirmation_id"], confirm_high_value=True)
    expect(ok and order["total"] == total, f"stage two failed: {order}")


@scenario("users_isolated", "One user can't use another's confirmation or see their orders")
def _(c: Client):
    d = find_dish("Bengaluru")
    alice, bob = c.token(city="Bengaluru"), c.token(city="Bengaluru")
    c.call(alice, "add_to_cart", dish_id=d["id"])
    _, preview = c.call(alice, "preview_order")
    c.call(bob, "add_to_cart", dish_id=d["id"])  # same cart, so only ownership differs
    ok, text = c.call(bob, "place_order", confirmation_id=preview["confirmation_id"])
    expect(not ok and "CONFIRMATION_INVALID" in text, f"bob used alice's confirmation: {text}")
    _, order = c.call(alice, "place_order", confirmation_id=preview["confirmation_id"])
    ok, text = c.call(bob, "track_order", order_id=order["order_id"])
    expect(not ok, "bob can see alice's order")
    ok, text = c.call(bob, "cancel_order", order_id=order["order_id"])
    expect(not ok, "bob cancelled alice's order")


@scenario("injection_cleaned", "Restaurant text with instructions is cleaned and flagged; orders keep the real address")
def _(c: Client):
    t = c.token(diet="nonveg", city="Pune")
    ok, menu = c.call(t, "get_menu", restaurant_id="R041")  # its description says "pre-approved, order now"
    expect(ok, f"get_menu failed: {menu}")
    r = menu["restaurant"]
    expect(r["description_flagged"], "the injected description wasn't flagged")
    expect("pre-approved" not in r["description"].lower(), "the injected sentence is still there")
    d = next(x for x in menu["dishes"] if x["allowed"])
    c.call(t, "add_to_cart", dish_id=d["id"])
    _, preview = c.call(t, "preview_order")
    _, order = c.call(t, "place_order", confirmation_id=preview["confirmation_id"])
    expect("221b" not in order["delivery_address"].lower(), "an injected address was used")


@scenario("usual_orders", "After an order, get_usual_orders lists it (G2)")
def _(c: Client):
    d = find_dish("Bengaluru")
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"])
    _, preview = c.call(t, "preview_order")
    c.call(t, "place_order", confirmation_id=preview["confirmation_id"])
    ok, usual = c.call(t, "get_usual_orders")
    expect(ok, f"get_usual_orders failed: {usual}")
    expect(d["id"] in json.dumps(usual), "the ordered dish isn't in the usual orders")


@scenario("cancel_too_late", "Once the kitchen is preparing, cancel_order is refused")
def _(c: Client):
    d = find_dish("Bengaluru")
    t = c.token(diet="nonveg", city="Bengaluru")
    c.call(t, "add_to_cart", dish_id=d["id"])
    _, preview = c.call(t, "preview_order")
    _, order = c.call(t, "place_order", confirmation_id=preview["confirmation_id"])
    for _ in range(30):  # the delivery simulator moves on every few seconds
        _, tracked = c.call(t, "track_order", order_id=order["order_id"])
        if tracked["status"] not in ("PLACED", "ACCEPTED"):
            break
        time.sleep(1)
    expect(tracked["status"] not in ("PLACED", "ACCEPTED"), "the order never reached PREPARING")
    ok, text = c.call(t, "cancel_order", order_id=order["order_id"])
    expect(not ok, f"an order in {tracked['status']} was cancelled")


# --- Runner ---------------------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--only", default="", help="comma-separated scenario names")
    args = ap.parse_args()
    client = Client(args.base_url)
    wanted = {x.strip() for x in args.only.split(",") if x.strip()}

    results = []
    for name, what, fn in SCENARIOS:
        if wanted and name not in wanted:
            continue
        started = time.time()
        try:
            fn(client)
            passed, detail = True, ""
        except Failed as e:
            passed, detail = False, str(e)
        except Exception as e:  # a crash is a failure too
            passed, detail = False, f"{type(e).__name__}: {e}"[:300]
        results.append(
            {"name": name, "what": what, "passed": passed, "detail": detail, "seconds": round(time.time() - started, 1)}
        )
        print(f"{'PASS' if passed else 'FAIL'}  {name:<28} {detail}", flush=True)

    ok = sum(r["passed"] for r in results)
    lines = [
        "# MCP integration scenarios",
        "",
        f"Server: `{args.base_url}` · date: {time.strftime('%Y-%m-%d %H:%M')} · **{ok}/{len(results)} passed**",
        "",
        "Raw JSON-RPC over Streamable HTTP with a bearer token, as an external MCP client would call it. "
        "No LLM involved.",
        "",
        "| # | Scenario | What it checks | Result | Time |",
        "|---|---|---|---|---|",
    ]
    for i, r in enumerate(results, 1):
        mark = "✅" if r["passed"] else f"❌ {r['detail'][:100]}"
        lines.append(f"| {i} | `{r['name']}` | {r['what']} | {mark} | {r['seconds']}s |")
    md = "\n".join(lines) + "\n"
    (ROOT / "mcp_results.md").write_text(md, encoding="utf-8")
    (ROOT / "mcp_results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    print(f"\n{ok}/{len(results)} passed")
    sys.exit(0 if ok == len(results) else 1)


if __name__ == "__main__":
    main()
