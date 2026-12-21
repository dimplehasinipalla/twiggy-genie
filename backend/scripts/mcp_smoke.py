"""End-to-end check of the MCP server with the official MCP client.

    python scripts/mcp_smoke.py http://127.0.0.1:8000

Gets a test token, lists the tools, and walks search -> menu -> cart -> preview ->
place -> track, plus the guardrail refusals.
"""

import asyncio
import sys

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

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


async def main(base: str) -> None:
    async with httpx2.AsyncClient(timeout=30) as http:
        r = await http.post(
            f"{base}/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
        )
        token = r.json()["token"]
        noauth = await http.post(f"{base}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        print("no token ->", noauth.status_code)

    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30) as http:
        async with Client(streamable_http_client(f"{base}/mcp", http_client=http)) as mcp:
            names = {t.name for t in (await mcp.list_tools()).tools}
            print("tools:", sorted(names))
            assert REQUIRED <= names, REQUIRED - names

            async def call(name, args=None):
                res = await mcp.call_tool(name, args or {})
                text = res.structured_content if not res.is_error else res.content[0].text
                return res.is_error, text

            err, res = await call("search_restaurants", {"min_spice": 3, "max_price": 300, "max_eta_minutes": 30})
            print("search:", err, res["count"], "restaurants;", [r["id"] for r in res["restaurants"]][:5])
            dish = res["restaurants"][0]["matching_dishes"][0]
            err, menu = await call("get_menu", {"restaurant_id": "R001"})
            print("get_menu R001:", err, len(menu["dishes"]), "dishes")
            print("add nonveg D0002:", await call("add_to_cart", {"dish_id": "D0002"}))
            err, cart = await call("add_to_cart", {"dish_id": dish["id"], "quantity": 1})
            print("add", dish["id"], "->", err, cart["total"])
            print("place without preview:", await call("place_order", {"confirmation_id": "cnf_fake"}))
            err, prev = await call("preview_order")
            print("preview:", err, prev["confirmation_id"][:8], prev["cart"]["total"])
            err, order = await call("place_order", {"confirmation_id": prev["confirmation_id"]})
            print("place:", err, order["order_id"], order["status"])
            err, tr = await call("track_order", {"order_id": order["order_id"]})
            print("track:", err, tr["status"])
            err, c = await call("cancel_order", {"order_id": order["order_id"]})
            print("cancel:", err, c if err else c["status"])


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
