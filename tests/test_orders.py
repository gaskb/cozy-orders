"""Automated test suite for Cozy Orders (happy paths, error paths, concurrency)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from app.db import init_db
from app.main import app


@pytest.fixture
async def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated AsyncClient backed by a fresh temporary SQLite DB."""
    db_file = tmp_path / "test_cozy_orders.db"
    monkeypatch.setenv("COZY_ORDERS_DB_PATH", str(db_file))
    await init_db(db_file)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def test_health_and_index(client: httpx.AsyncClient):
    r_health = await client.get("/health")
    assert r_health.status_code == 200
    body = r_health.json()
    assert body["status"] == "ok"
    assert "ui_version" in body and "api_version" in body

    r_index = await client.get("/")
    assert r_index.status_code == 200
    assert "Cozy Orders" in r_index.text
    assert "version-badge" in r_index.text
    assert "/static/favicon.svg" in r_index.text

    r_fav = await client.get("/static/favicon.svg")
    assert r_fav.status_code == 200
    assert "<svg" in r_fav.text


async def test_create_list_and_edit_title_by_other_user(client: httpx.AsyncClient):
    r1 = await client.post(
        "/api/orders",
        json={
            "order_date": "2026-12-16",
            "title": "Sushi da Sakura",
            "menu_url": "https://example.com/menu",
            "user_name": "Mario",
        },
    )
    assert r1.status_code == 201
    assert r1.json()["title"] == "Sushi da Sakura"
    assert r1.json()["created_by"] == "Mario"

    # Second user updates title
    r_patch = await client.patch(
        "/api/orders/2026-12-16",
        json={"title": "Sushi Sakura + Pokè", "user_name": "Giulia"},
    )
    assert r_patch.status_code == 200
    data = r_patch.json()
    assert data["title"] == "Sushi Sakura + Pokè"
    assert data["updated_by"] == "Giulia"
    assert any(ev["action"] == "update_title" and ev["user_name"] == "Giulia" for ev in data["recent_activity"])

    # List orders
    r_list = await client.get("/api/orders")
    assert r_list.status_code == 200
    assert len(r_list.json()) == 1
    assert r_list.json()[0]["order_date"] == "2026-12-16"


async def test_merge_items_and_ownership_decrement_rules(client: httpx.AsyncClient):
    await client.post(
        "/api/orders",
        json={"order_date": "2026-12-17", "title": "Pizzeria", "user_name": "Mario"},
    )

    # Mario adds 2x "14"
    r_add1 = await client.post(
        "/api/orders/2026-12-17/items",
        json={"product": " 14 ", "quantity": 2, "user_name": "Mario"},
    )
    assert r_add1.status_code == 200
    item_id = r_add1.json()["items"][0]["id"]
    assert r_add1.json()["items"][0]["total_quantity"] == 2

    # Giulia adds 1x "14" via add form -> merged into same item
    r_add2 = await client.post(
        "/api/orders/2026-12-17/items",
        json={"product": "14", "quantity": 1, "user_name": "Giulia"},
    )
    assert r_add2.status_code == 200
    items = r_add2.json()["items"]
    assert len(items) == 1
    assert items[0]["total_quantity"] == 3

    # Luca (who hasn't added anything) CANNOT decrement
    r_forbid = await client.post(
        f"/api/orders/2026-12-17/items/{item_id}/decrement",
        json={"user_name": "Luca"},
    )
    assert r_forbid.status_code == 403

    # Luca CAN increment (+1)
    r_inc = await client.post(
        f"/api/orders/2026-12-17/items/{item_id}/increment",
        json={"user_name": "Luca"},
    )
    assert r_inc.status_code == 200
    assert r_inc.json()["items"][0]["total_quantity"] == 4

    # Now Luca CAN decrement his 1 unit (with different casing/spaces!)
    r_dec_luca = await client.post(
        f"/api/orders/2026-12-17/items/{item_id}/decrement",
        json={"user_name": "  luca  "},
    )
    assert r_dec_luca.status_code == 200
    assert r_dec_luca.json()["items"][0]["total_quantity"] == 3

    # Luca tries to decrement a second time -> 403 Forbidden
    r_dec_luca2 = await client.post(
        f"/api/orders/2026-12-17/items/{item_id}/decrement",
        json={"user_name": "Luca"},
    )
    assert r_dec_luca2.status_code == 403


async def test_decrement_removes_item_when_zero(client: httpx.AsyncClient):
    r_add = await client.post(
        "/api/orders/2026-12-18/items",
        json={"product": "Margherita", "quantity": 1, "user_name": "Anna"},
    )
    assert r_add.status_code == 200
    item_id = r_add.json()["items"][0]["id"]

    r_dec = await client.post(
        f"/api/orders/2026-12-18/items/{item_id}/decrement",
        json={"user_name": "Anna"},
    )
    assert r_dec.status_code == 200
    assert r_dec.json()["items"] == []
    assert r_dec.json()["total_quantity"] == 0


async def test_closed_order_blocks_modifications(client: httpx.AsyncClient):
    r_add = await client.post(
        "/api/orders/2026-12-19/items",
        json={"product": "Nigiri Salmone", "quantity": 2, "user_name": "Mario"},
    )
    item_id = r_add.json()["items"][0]["id"]

    # Close order
    r_close = await client.patch(
        "/api/orders/2026-12-19",
        json={"is_closed": True, "user_name": "Mario"},
    )
    assert r_close.status_code == 200
    assert r_close.json()["is_closed"] is True

    # Adding, incrementing, decrementing all return 409
    assert (
        await client.post(
            "/api/orders/2026-12-19/items",
            json={"product": "Uramaki", "quantity": 1, "user_name": "Giulia"},
        )
    ).status_code == 409
    assert (
        await client.post(
            f"/api/orders/2026-12-19/items/{item_id}/increment",
            json={"user_name": "Mario"},
        )
    ).status_code == 409
    assert (
        await client.post(
            f"/api/orders/2026-12-19/items/{item_id}/decrement",
            json={"user_name": "Mario"},
        )
    ).status_code == 409


async def test_error_paths_validation_and_not_found(client: httpx.AsyncClient):
    # Invalid date format
    assert (await client.get("/api/orders/16-12-2026")).status_code == 422

    # Missing order
    assert (await client.get("/api/orders/2026-01-01")).status_code == 404

    # Duplicate order date
    assert (
        await client.post(
            "/api/orders",
            json={"order_date": "2026-12-20", "title": "A", "user_name": "Mario"},
        )
    ).status_code == 201
    assert (
        await client.post(
            "/api/orders",
            json={"order_date": "2026-12-20", "title": "B", "user_name": "Giulia"},
        )
    ).status_code == 409

    # Invalid payloads (empty user, zero quantity)
    assert (
        await client.post(
            "/api/orders/2026-12-20/items",
            json={"product": "Pizza", "quantity": 0, "user_name": "Mario"},
        )
    ).status_code == 422
    assert (
        await client.post(
            "/api/orders/2026-12-20/items",
            json={"product": "Pizza", "quantity": 1, "user_name": "   "},
        )
    ).status_code == 422

    # Missing item id
    assert (
        await client.post(
            "/api/orders/2026-12-20/items/99999/increment",
            json={"user_name": "Mario"},
        )
    ).status_code == 404


async def test_concurrent_increments_wal_integrity(client: httpx.AsyncClient):
    """Ensure SQLite WAL handles concurrent writes without locking or lost updates."""
    r_add = await client.post(
        "/api/orders/2026-12-21/items",
        json={"product": "Gyoza", "quantity": 1, "user_name": "User0"},
    )
    item_id = r_add.json()["items"][0]["id"]

    async def inc(idx: int):
        res = await client.post(
            f"/api/orders/2026-12-21/items/{item_id}/increment",
            json={"user_name": f"User{idx}"},
        )
        assert res.status_code == 200

    await asyncio.gather(*(inc(i) for i in range(1, 16)))

    final = await client.get("/api/orders/2026-12-21")
    assert final.status_code == 200
    assert final.json()["items"][0]["total_quantity"] == 16
    assert len(final.json()["participants"]) == 16


async def test_summary_page_html_text_and_errors(client: httpx.AsyncClient):
    await client.post(
        "/api/orders",
        json={"order_date": "2026-12-22", "title": "Sushi Ufficio", "user_name": "Mario"},
    )
    await client.post(
        "/api/orders/2026-12-22/items",
        json={"product": "14", "quantity": 2, "user_name": "Mario"},
    )
    await client.post(
        "/api/orders/2026-12-22/items",
        json={"product": "14", "quantity": 1, "user_name": "Giulia"},
    )

    # HTML summary page
    r_html = await client.get("/orders/2026-12-22/riepilogo")
    assert r_html.status_code == 200
    assert "Sushi Ufficio" in r_html.text
    assert "- 14  x3" in r_html.text
    assert "Mario (2 pz): 14 x2" in r_html.text
    assert "Giulia (1 pz): 14 x1" in r_html.text

    # Plain-text summary
    r_txt = await client.get("/orders/2026-12-22/riepilogo?format=text")
    assert r_txt.status_code == 200
    assert r_txt.headers["content-type"].startswith("text/plain")
    assert "Totale pezzi: 3" in r_txt.text

    # Error paths
    assert (await client.get("/orders/2026-01-01/riepilogo")).status_code == 404
    assert (await client.get("/orders/not-a-date/riepilogo")).status_code == 422


async def test_optional_prices_totals_update_and_errors(client: httpx.AsyncClient):
    # Add priced item with Italian comma decimal
    r1 = await client.post(
        "/api/orders/2026-12-23/items",
        json={"product": "Margherita", "quantity": 2, "unit_price": "7,50", "user_name": "Mario"},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    item_pizza_id = d1["items"][0]["id"]
    assert d1["items"][0]["unit_price_cents"] == 750
    assert d1["items"][0]["line_total_cents"] == 1500
    assert d1["total_cents"] == 1500
    assert d1["has_unpriced_items"] is False

    # Giulia adds unpriced item -> order has_unpriced_items=True
    r2 = await client.post(
        "/api/orders/2026-12-23/items",
        json={"product": "Acqua", "quantity": 1, "user_name": "Giulia"},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    item_water_id = next(i["id"] for i in d2["items"] if i["product_label"] == "Acqua")
    assert d2["total_cents"] == 1500
    assert d2["has_unpriced_items"] is True

    # Set price on Acqua via PATCH
    r3 = await client.patch(
        f"/api/orders/2026-12-23/items/{item_water_id}/price",
        json={"unit_price": "2.00", "user_name": "Giulia"},
    )
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["total_cents"] == 1700
    assert d3["has_unpriced_items"] is False
    by_user = {p["user_name"]: p["total_cents"] for p in d3["participants"]}
    assert by_user == {"Mario": 1500, "Giulia": 200}

    # Summary includes euro totals and dedicated per-person totals section
    r_sum = await client.get("/orders/2026-12-23/riepilogo?format=text")
    assert r_sum.status_code == 200
    assert "€ 7,50 cad = € 15,00" in r_sum.text
    assert "Totale: € 17,00" in r_sum.text
    assert "TOTALE PER PERSONA" in r_sum.text
    assert "- Mario: € 15,00 (2 pz)" in r_sum.text
    assert "- Giulia: € 2,00 (1 pz)" in r_sum.text

    # Error paths: negative price, invalid string, missing item, closed order
    assert (
        await client.patch(
            f"/api/orders/2026-12-23/items/{item_pizza_id}/price",
            json={"unit_price": "-3.00", "user_name": "Mario"},
        )
    ).status_code == 422
    assert (
        await client.patch(
            f"/api/orders/2026-12-23/items/{item_pizza_id}/price",
            json={"unit_price": "abc", "user_name": "Mario"},
        )
    ).status_code == 422
    assert (
        await client.patch(
            "/api/orders/2026-12-23/items/99999/price",
            json={"unit_price": "5", "user_name": "Mario"},
        )
    ).status_code == 404
    await client.patch(
        "/api/orders/2026-12-23",
        json={"is_closed": True, "user_name": "Mario"},
    )
    assert (
        await client.patch(
            f"/api/orders/2026-12-23/items/{item_pizza_id}/price",
            json={"unit_price": "8.00", "user_name": "Mario"},
        )
    ).status_code == 409


