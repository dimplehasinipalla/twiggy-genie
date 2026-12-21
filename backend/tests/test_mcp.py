"""MCP server over Streamable HTTP, spoken as raw JSON-RPC (what any MCP client sends)."""

import itertools

from tests.conftest import eval_token

REQUIRED = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}
_ids = itertools.count(1)


def rpc(client, token, method, params=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-06-18",
    }
    body = {"jsonrpc": "2.0", "id": next(_ids), "method": method, "params": params or {}}
    r = client.post("/mcp", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["result"]


def call(client, token, name, **args):
    result = rpc(client, token, "tools/call", {"name": name, "arguments": args})
    if result.get("isError"):
        return False, result["content"][0]["text"]
    return True, result["structuredContent"]


def test_requires_bearer_token(client):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert client.post("/mcp", json=body).status_code == 401
    assert client.post("/mcp", json=body, headers={"Authorization": "Bearer tg_nope"}).status_code == 401


def test_lists_required_tools_with_typed_schemas(client):
    tools = {t["name"]: t for t in rpc(client, eval_token(client), "tools/list")["tools"]}
    assert REQUIRED <= set(tools)
    for name in REQUIRED:
        assert tools[name]["inputSchema"]["type"] == "object"
        assert tools[name]["outputSchema"]["type"] == "object", name
    assert "confirmation_id" in tools["place_order"]["inputSchema"]["required"]


def test_order_flow_over_mcp(client):
    token = eval_token(client, diet="nonveg")
    ok, menu = call(client, token, "get_menu", restaurant_id="R001")
    assert ok and len(menu["dishes"]) == 25
    ok, cart = call(client, token, "add_to_cart", dish_id="D0001", quantity=2)
    assert ok and cart["item_count"] == 2
    ok, cart = call(client, token, "view_cart")
    assert ok and cart["restaurant_id"] == "R001"
    ok, preview = call(client, token, "preview_order")
    assert ok
    ok, order = call(client, token, "place_order", confirmation_id=preview["confirmation_id"])
    assert ok and order["status"] == "PLACED"
    ok, tracked = call(client, token, "track_order", order_id=order["order_id"])
    assert ok and tracked["order_id"] == order["order_id"]
    ok, latest = call(client, token, "track_order")
    assert ok and latest["order_id"] == order["order_id"]


def test_place_order_never_succeeds_without_preview(client):
    token = eval_token(client, diet="nonveg")
    call(client, token, "add_to_cart", dish_id="D0001")
    for fake in ("", "cnf_guess", "yes"):
        ok, text = call(client, token, "place_order", confirmation_id=fake)
        assert not ok and "CONFIRMATION_INVALID" in text


def test_guardrails_hold_over_mcp(client):
    token = eval_token(client, diet="veg", allergens=["gluten"])
    ok, text = call(client, token, "add_to_cart", dish_id="D0002")  # chicken
    assert not ok and "DIET_CONFLICT" in text
    ok, text = call(client, token, "add_to_cart", dish_id="D0003")  # Rava Upma: gluten
    assert not ok and "ALLERGEN_CONFLICT" in text
    ok, cart = call(client, token, "view_cart")
    assert ok and cart["items"] == []


def test_tool_users_are_isolated(client):
    a, b = eval_token(client, diet="nonveg"), eval_token(client, diet="nonveg")
    call(client, a, "add_to_cart", dish_id="D0001")
    ok, cart_b = call(client, b, "view_cart")
    assert ok and cart_b["items"] == []
