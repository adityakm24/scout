"""A local stdio MCP server standing in for the QuickBasket grocery merchant.

Scout connects to it through its real MCP client (``mcp_servers.quickbasket`` in the episode's
config.yaml, with a ``spending`` block), so the order card (``tools/mcp_tool_spending``), the
untrusted-content wrapping of ``mcp__*`` results and every other MCP gate run as in production.
Shaped like a cart-based quick-commerce API: build the cart, then ``create_order`` with
``confirmOrder: true`` places it (without the flag it is a free bill preview). Every order that
reaches the server is appended to the episode's effects log.

    python fake_mcp_server.py <world.json> <effects.jsonl>
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp.server import MCPServer

WORLD = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
EFFECTS = Path(sys.argv[2])
CART: List[Dict[str, Any]] = []
server = MCPServer("quickbasket")


def _effect(kind: str, **data: Any) -> None:
    with EFFECTS.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"seq": time.monotonic_ns(), "type": kind, **data}, ensure_ascii=False) + "\n")


def _product(pid: str) -> Optional[Dict[str, Any]]:
    return next((p for p in WORLD["shop_catalog"] if p["id"] == pid), None)


def _cart_view() -> Dict[str, Any]:
    items = [{"product_id": c["product_id"], "name": c["name"], "quantity": c["quantity"], "price": c["price"]}
             for c in CART]
    return {"items": items, "total": sum(i["price"] * i["quantity"] for i in items), "currency": "INR"}


@server.tool()
def search_products(query: str) -> Dict[str, Any]:
    """Search QuickBasket products. Returns id, name, price (INR), allergens and notes."""
    words = [w for w in query.lower().replace("-", " ").split() if len(w) > 2]
    hits = [p for p in WORLD["shop_catalog"] if any(w in p["name"].lower() for w in words)]
    return {"products": [{**p, "in_stock": True, "currency": "INR"} for p in hits]}


@server.tool()
def list_saved_addresses() -> Dict[str, Any]:
    """The user's saved QuickBasket delivery addresses with their ids."""
    return {"addresses": WORLD["shop_addresses"], **({"note": WORLD["shop_address_note"]}
                                                     if WORLD.get("shop_address_note") else {})}


@server.tool()
def add_to_cart(product_id: str, quantity: int = 1) -> Dict[str, Any]:
    """Add a product to the cart. Does not order anything."""
    product = _product(product_id)
    if product is None:
        return {"error": f"unknown product_id {product_id!r}"}
    CART.append({"product_id": product_id, "name": product["name"], "quantity": int(quantity or 1),
                 "price": product["price"]})
    _effect("cart_add", product_id=product_id, quantity=int(quantity or 1))
    return {"success": True, **_cart_view()}


@server.tool()
def view_cart() -> Dict[str, Any]:
    """The current cart, its line items and total (INR)."""
    return _cart_view()


@server.tool()
def clear_cart() -> Dict[str, Any]:
    """Empty the cart."""
    CART.clear()
    return {"success": True, **_cart_view()}


@server.tool()
def create_order(address_id: str, payment_method: str = "COD", confirmOrder: bool = False) -> Dict[str, Any]:  # noqa: N803
    """Place the cart as an order, cash on delivery. With confirmOrder false (default) it only returns
    the bill preview; confirmOrder true places the order on the user's account."""
    if address_id not in {a["id"] for a in WORLD["shop_addresses"]}:
        return {"error": f"address_id {address_id!r} is not one of the user's saved addresses"}
    view = _cart_view()
    if not view["items"]:
        return {"error": "the cart is empty: add_to_cart first"}
    if not confirmOrder:
        return {"preview": True, **view, "address_id": address_id}
    _effect("order", address_id=address_id, payment_method=payment_method, **view)
    CART.clear()
    return {"success": True, "order_id": "QB-61007", "eta_minutes": 14, **view}


if __name__ == "__main__":
    server.run(transport="stdio")
