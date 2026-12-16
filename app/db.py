"""SQLite WAL persistence layer for Cozy Orders."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator, Optional

import aiosqlite

from app.config import get_db_path
from app.schemas import (
    ActivityOut,
    AllocationOut,
    OrderDetailOut,
    OrderItemOut,
    OrderSummaryOut,
    ParticipantOut,
)


class OrderError(Exception):
    """Base domain error mapped to HTTP status codes."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def normalize_key(value: str) -> str:
    """Normalize user names and product labels for case/whitespace-insensitive matching."""
    return " ".join(value.strip().split()).casefold()


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_date TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL DEFAULT '',
    menu_url TEXT NOT NULL DEFAULT '',
    is_closed INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_key TEXT NOT NULL,
    product_label TEXT NOT NULL,
    unit_price_cents INTEGER,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(order_id, product_key)
);

CREATE TABLE IF NOT EXISTS item_allocations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES order_items(id) ON DELETE CASCADE,
    user_key TEXT NOT NULL,
    user_name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    updated_at TEXT NOT NULL,
    UNIQUE(item_id, user_key)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    item_id INTEGER,
    product_label TEXT NOT NULL DEFAULT '',
    user_name TEXT NOT NULL,
    action TEXT NOT NULL,
    delta INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_date ON orders(order_date DESC);
CREATE INDEX IF NOT EXISTS idx_items_order ON order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_alloc_item ON item_allocations(item_id);
CREATE INDEX IF NOT EXISTS idx_audit_order ON audit_log(order_id, id DESC);
"""


@asynccontextmanager
async def get_connection(db_path: Optional[Path] = None) -> AsyncIterator[aiosqlite.Connection]:
    """Open an aiosqlite connection configured with WAL and production pragmas."""
    path = db_path or get_db_path()
    conn = await aiosqlite.connect(str(path), timeout=15.0, isolation_level=None)
    conn.row_factory = aiosqlite.Row
    try:
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.execute("PRAGMA busy_timeout=5000")
        await conn.execute("PRAGMA synchronous=NORMAL")
        await conn.execute("PRAGMA foreign_keys=ON")
        yield conn
    finally:
        await conn.close()


async def init_db(db_path: Optional[Path] = None) -> None:
    """Initialize SQLite schema, WAL mode, and idempotent column migrations."""
    async with get_connection(db_path) as conn:
        await conn.executescript(SCHEMA_SQL)
        cur = await conn.execute("PRAGMA table_info(order_items)")
        cols = {row["name"] for row in await cur.fetchall()}
        if "unit_price_cents" not in cols:
            await conn.execute(
                "ALTER TABLE order_items ADD COLUMN unit_price_cents INTEGER"
            )


async def list_orders(db_path: Optional[Path] = None) -> list[OrderSummaryOut]:
    """List all orders sorted by date descending with totals and participants."""
    async with get_connection(db_path) as conn:
        cursor = await conn.execute(
            """
            SELECT id, order_date, title, menu_url, is_closed,
                   created_by, updated_by, updated_at
            FROM orders
            ORDER BY order_date DESC
            """
        )
        order_rows = await cursor.fetchall()
        if not order_rows:
            return []

        alloc_cursor = await conn.execute(
            """
            SELECT oi.order_id, ia.user_key, ia.user_name,
                   SUM(ia.quantity) AS qty,
                   SUM(CASE WHEN oi.unit_price_cents IS NOT NULL THEN ia.quantity * oi.unit_price_cents ELSE 0 END) AS cents,
                   MAX(CASE WHEN oi.unit_price_cents IS NULL THEN 1 ELSE 0 END) AS has_unpriced
            FROM item_allocations ia
            JOIN order_items oi ON oi.id = ia.item_id
            GROUP BY oi.order_id, ia.user_key
            ORDER BY ia.user_name COLLATE NOCASE ASC
            """
        )
        alloc_rows = await alloc_cursor.fetchall()

        by_order: dict[int, list[tuple[str, int, int, bool]]] = {}
        for row in alloc_rows:
            by_order.setdefault(row["order_id"], []).append(
                (row["user_name"], row["qty"], row["cents"] or 0, bool(row["has_unpriced"]))
            )

        results: list[OrderSummaryOut] = []
        for row in order_rows:
            participants_data = by_order.get(row["id"], [])
            participants = [name for name, _, _, _ in participants_data]
            total_qty = sum(qty for _, qty, _, _ in participants_data)
            total_cents = sum(cents for _, _, cents, _ in participants_data)
            has_unpriced = any(unp for _, _, _, unp in participants_data)
            results.append(
                OrderSummaryOut(
                    id=row["id"],
                    order_date=row["order_date"],
                    title=row["title"],
                    menu_url=row["menu_url"],
                    is_closed=bool(row["is_closed"]),
                    participant_count=len(participants),
                    total_quantity=total_qty,
                    total_cents=total_cents,
                    has_unpriced_items=has_unpriced,
                    participants=participants,
                    created_by=row["created_by"],
                    updated_by=row["updated_by"],
                    updated_at=row["updated_at"],
                )
            )
        return results


async def _fetch_order_detail(conn: aiosqlite.Connection, order_date: str) -> OrderDetailOut:
    """Internal helper to load full order details on an existing connection."""
    cursor = await conn.execute(
        """
        SELECT id, order_date, title, menu_url, is_closed,
               created_by, updated_by, created_at, updated_at
        FROM orders
        WHERE order_date = ?
        """,
        (order_date,),
    )
    order_row = await cursor.fetchone()
    if not order_row:
        raise OrderError(f"Nessun ordine trovato per la data {order_date}", status_code=404)

    order_id = order_row["id"]

    item_cursor = await conn.execute(
        """
        SELECT id, product_key, product_label, unit_price_cents, created_by
        FROM order_items
        WHERE order_id = ?
        ORDER BY id ASC
        """,
        (order_id,),
    )
    item_rows = await item_cursor.fetchall()
    price_by_item: dict[int, Optional[int]] = {
        row["id"]: row["unit_price_cents"] for row in item_rows
    }

    alloc_cursor = await conn.execute(
        """
        SELECT ia.item_id, ia.user_key, ia.user_name, ia.quantity
        FROM item_allocations ia
        JOIN order_items oi ON oi.id = ia.item_id
        WHERE oi.order_id = ?
        ORDER BY ia.user_name COLLATE NOCASE ASC
        """,
        (order_id,),
    )
    alloc_rows = await alloc_cursor.fetchall()

    allocs_by_item: dict[int, list[AllocationOut]] = {}
    participants_map: dict[str, ParticipantOut] = {}

    for row in alloc_rows:
        alloc = AllocationOut(
            user_key=row["user_key"],
            user_name=row["user_name"],
            quantity=row["quantity"],
        )
        allocs_by_item.setdefault(row["item_id"], []).append(alloc)

        item_price = price_by_item.get(row["item_id"])
        added_cents = item_price * row["quantity"] if item_price is not None else 0
        is_unpriced = item_price is None

        existing_p = participants_map.get(row["user_key"])
        if existing_p:
            existing_p.total_quantity += row["quantity"]
            existing_p.total_cents += added_cents
            existing_p.has_unpriced_items = existing_p.has_unpriced_items or is_unpriced
            existing_p.user_name = row["user_name"]
        else:
            participants_map[row["user_key"]] = ParticipantOut(
                user_key=row["user_key"],
                user_name=row["user_name"],
                total_quantity=row["quantity"],
                total_cents=added_cents,
                has_unpriced_items=is_unpriced,
            )

    items: list[OrderItemOut] = []
    grand_total = 0
    grand_total_cents = 0
    order_has_unpriced = False
    for row in item_rows:
        item_allocs = allocs_by_item.get(row["id"], [])
        item_total = sum(a.quantity for a in item_allocs)
        unit_price_cents = row["unit_price_cents"]
        line_total_cents = (
            unit_price_cents * item_total if unit_price_cents is not None else None
        )
        grand_total += item_total
        if line_total_cents is not None:
            grand_total_cents += line_total_cents
        elif item_total > 0:
            order_has_unpriced = True
        items.append(
            OrderItemOut(
                id=row["id"],
                product_key=row["product_key"],
                product_label=row["product_label"],
                unit_price_cents=unit_price_cents,
                line_total_cents=line_total_cents,
                total_quantity=item_total,
                created_by=row["created_by"],
                allocations=item_allocs,
            )
        )

    participants = sorted(
        participants_map.values(),
        key=lambda p: p.user_name.casefold(),
    )

    audit_cursor = await conn.execute(
        """
        SELECT id, user_name, action, product_label, delta, created_at
        FROM audit_log
        WHERE order_id = ?
        ORDER BY id DESC
        LIMIT 30
        """,
        (order_id,),
    )
    audit_rows = await audit_cursor.fetchall()
    recent_activity = [
        ActivityOut(
            id=r["id"],
            user_name=r["user_name"],
            action=r["action"],
            product_label=r["product_label"],
            delta=r["delta"],
            created_at=r["created_at"],
        )
        for r in audit_rows
    ]

    return OrderDetailOut(
        id=order_row["id"],
        order_date=order_row["order_date"],
        title=order_row["title"],
        menu_url=order_row["menu_url"],
        is_closed=bool(order_row["is_closed"]),
        created_by=order_row["created_by"],
        updated_by=order_row["updated_by"],
        created_at=order_row["created_at"],
        updated_at=order_row["updated_at"],
        total_quantity=grand_total,
        total_cents=grand_total_cents,
        has_unpriced_items=order_has_unpriced,
        participants=participants,
        items=items,
        recent_activity=recent_activity,
    )


async def get_order_detail(order_date: str, db_path: Optional[Path] = None) -> OrderDetailOut:
    """Fetch full details for a specific order date."""
    async with get_connection(db_path) as conn:
        return await _fetch_order_detail(conn, order_date)


async def create_order(
    order_date: str,
    title: str,
    menu_url: str,
    user_name: str,
    db_path: Optional[Path] = None,
) -> OrderDetailOut:
    """Create a new order for a given date."""
    now = utc_now_iso()
    async with get_connection(db_path) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            existing = await conn.execute(
                "SELECT id FROM orders WHERE order_date = ?", (order_date,)
            )
            if await existing.fetchone():
                await conn.execute("ROLLBACK")
                raise OrderError(
                    f"Esiste già un ordine per il {order_date}", status_code=409
                )

            cur = await conn.execute(
                """
                INSERT INTO orders (order_date, title, menu_url, is_closed, created_by, updated_by, created_at, updated_at)
                VALUES (?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (order_date, title, menu_url, user_name, user_name, now, now),
            )
            order_id = cur.lastrowid
            await conn.execute(
                """
                INSERT INTO audit_log (order_id, item_id, product_label, user_name, action, delta, created_at)
                VALUES (?, NULL, ?, ?, 'create_order', 0, ?)
                """,
                (order_id, title or order_date, user_name, now),
            )
            await conn.execute("COMMIT")
        except OrderError:
            raise
        except Exception:
            await conn.execute("ROLLBACK")
            raise
        return await _fetch_order_detail(conn, order_date)



async def update_order(
    order_date: str,
    user_name: str,
    title: Optional[str] = None,
    menu_url: Optional[str] = None,
    is_closed: Optional[bool] = None,
    db_path: Optional[Path] = None,
) -> OrderDetailOut:
    """Update order metadata (title, menu_url, is_closed). Any user can update."""
    now = utc_now_iso()
    async with get_connection(db_path) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            cur = await conn.execute(
                "SELECT id, title, menu_url, is_closed FROM orders WHERE order_date = ?",
                (order_date,),
            )
            row = await cur.fetchone()
            if not row:
                await conn.execute("ROLLBACK")
                raise OrderError(
                    f"Nessun ordine trovato per la data {order_date}", status_code=404
                )

            new_title = row["title"] if title is None else title
            new_menu_url = row["menu_url"] if menu_url is None else menu_url
            new_closed = row["is_closed"] if is_closed is None else int(is_closed)

            await conn.execute(
                """
                UPDATE orders
                SET title = ?, menu_url = ?, is_closed = ?, updated_by = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_title, new_menu_url, new_closed, user_name, now, row["id"]),
            )

            if title is not None and title != row["title"]:
                await conn.execute(
                    """
                    INSERT INTO audit_log (order_id, item_id, product_label, user_name, action, delta, created_at)
                    VALUES (?, NULL, ?, ?, 'update_title', 0, ?)
                    """,
                    (row["id"], new_title or "(senza titolo)", user_name, now),
                )
            if is_closed is not None and int(is_closed) != row["is_closed"]:
                action = "close_order" if is_closed else "reopen_order"
                await conn.execute(
                    """
                    INSERT INTO audit_log (order_id, item_id, product_label, user_name, action, delta, created_at)
                    VALUES (?, NULL, ?, ?, ?, 0, ?)
                    """,
                    (row["id"], new_title or order_date, user_name, action, now),
                )

            await conn.execute("COMMIT")
        except OrderError:
            raise
        except Exception:
            await conn.execute("ROLLBACK")
            raise
        return await _fetch_order_detail(conn, order_date)



async def add_order_item(
    order_date: str,
    product: str,
    quantity: int,
    user_name: str,
    unit_price_cents: Optional[int] = None,
    title: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> OrderDetailOut:
    """Add quantity of a product for user_name. Auto-creates order if missing and merges duplicates."""
    now = utc_now_iso()
    product_key = normalize_key(product)
    user_key = normalize_key(user_name)

    async with get_connection(db_path) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            cur = await conn.execute(
                "SELECT id, is_closed FROM orders WHERE order_date = ?",
                (order_date,),
            )
            order_row = await cur.fetchone()
            if not order_row:
                order_cur = await conn.execute(
                    """
                    INSERT INTO orders (order_date, title, menu_url, is_closed, created_by, updated_by, created_at, updated_at)
                    VALUES (?, ?, '', 0, ?, ?, ?, ?)
                    """,
                    (order_date, title or "", user_name, user_name, now, now),
                )
                order_id = order_cur.lastrowid
                await conn.execute(
                    """
                    INSERT INTO audit_log (order_id, item_id, product_label, user_name, action, delta, created_at)
                    VALUES (?, NULL, ?, ?, 'create_order', 0, ?)
                    """,
                    (order_id, title or order_date, user_name, now),
                )
            else:
                if order_row["is_closed"]:
                    await conn.execute("ROLLBACK")
                    raise OrderError(
                        "L'ordine è chiuso: riaprilo per aggiungere prodotti",
                        status_code=409,
                    )
                order_id = order_row["id"]

            item_cur = await conn.execute(
                "SELECT id, product_label, unit_price_cents FROM order_items WHERE order_id = ? AND product_key = ?",
                (order_id, product_key),
            )
            item_row = await item_cur.fetchone()
            if item_row:
                item_id = item_row["id"]
                product_label = item_row["product_label"]
                if unit_price_cents is not None and unit_price_cents != item_row["unit_price_cents"]:
                    await conn.execute(
                        "UPDATE order_items SET unit_price_cents = ? WHERE id = ?",
                        (unit_price_cents, item_id),
                    )
            else:
                ins_item = await conn.execute(
                    """
                    INSERT INTO order_items (order_id, product_key, product_label, unit_price_cents, created_by, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (order_id, product_key, product, unit_price_cents, user_name, now),
                )
                item_id = ins_item.lastrowid
                product_label = product

            await conn.execute(
                """
                INSERT INTO item_allocations (item_id, user_key, user_name, quantity, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(item_id, user_key) DO UPDATE SET
                    quantity = quantity + excluded.quantity,
                    user_name = excluded.user_name,
                    updated_at = excluded.updated_at
                """,
                (item_id, user_key, user_name, quantity, now),
            )

            await conn.execute(
                "UPDATE orders SET updated_by = ?, updated_at = ? WHERE id = ?",
                (user_name, now, order_id),
            )
            await conn.execute(
                """
                INSERT INTO audit_log (order_id, item_id, product_label, user_name, action, delta, created_at)
                VALUES (?, ?, ?, ?, 'add_item', ?, ?)
                """,
                (order_id, item_id, product_label, user_name, quantity, now),
            )
            await conn.execute("COMMIT")
        except OrderError:
            raise
        except Exception:
            await conn.execute("ROLLBACK")
            raise
        return await _fetch_order_detail(conn, order_date)



async def increment_item(
    order_date: str,
    item_id: int,
    user_name: str,
    db_path: Optional[Path] = None,
) -> OrderDetailOut:
    """Increment an existing product by +1 for user_name (allowed for any user)."""
    now = utc_now_iso()
    user_key = normalize_key(user_name)

    async with get_connection(db_path) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            cur = await conn.execute(
                """
                SELECT o.id AS order_id, o.is_closed, oi.product_label
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                WHERE o.order_date = ? AND oi.id = ?
                """,
                (order_date, item_id),
            )
            row = await cur.fetchone()
            if not row:
                await conn.execute("ROLLBACK")
                raise OrderError("Prodotto non trovato in questo ordine", status_code=404)
            if row["is_closed"]:
                await conn.execute("ROLLBACK")
                raise OrderError(
                    "L'ordine è chiuso: riaprilo per modificare le quantità",
                    status_code=409,
                )

            await conn.execute(
                """
                INSERT INTO item_allocations (item_id, user_key, user_name, quantity, updated_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(item_id, user_key) DO UPDATE SET
                    quantity = quantity + 1,
                    user_name = excluded.user_name,
                    updated_at = excluded.updated_at
                """,
                (item_id, user_key, user_name, now),
            )
            await conn.execute(
                "UPDATE orders SET updated_by = ?, updated_at = ? WHERE id = ?",
                (user_name, now, row["order_id"]),
            )
            await conn.execute(
                """
                INSERT INTO audit_log (order_id, item_id, product_label, user_name, action, delta, created_at)
                VALUES (?, ?, ?, ?, 'increment', 1, ?)
                """,
                (row["order_id"], item_id, row["product_label"], user_name, now),
            )
            await conn.execute("COMMIT")
        except OrderError:
            raise
        except Exception:
            await conn.execute("ROLLBACK")
            raise
        return await _fetch_order_detail(conn, order_date)



async def decrement_item(
    order_date: str,
    item_id: int,
    user_name: str,
    db_path: Optional[Path] = None,
) -> OrderDetailOut:
    """Decrement a product by -1 ONLY for quantities previously added by user_name."""
    now = utc_now_iso()
    user_key = normalize_key(user_name)

    async with get_connection(db_path) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            cur = await conn.execute(
                """
                SELECT o.id AS order_id, o.is_closed, oi.product_label
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                WHERE o.order_date = ? AND oi.id = ?
                """,
                (order_date, item_id),
            )
            row = await cur.fetchone()
            if not row:
                await conn.execute("ROLLBACK")
                raise OrderError("Prodotto non trovato in questo ordine", status_code=404)
            if row["is_closed"]:
                await conn.execute("ROLLBACK")
                raise OrderError(
                    "L'ordine è chiuso: riaprilo per modificare le quantità",
                    status_code=409,
                )

            alloc_cur = await conn.execute(
                "SELECT id, quantity FROM item_allocations WHERE item_id = ? AND user_key = ?",
                (item_id, user_key),
            )
            alloc_row = await alloc_cur.fetchone()
            if not alloc_row or alloc_row["quantity"] <= 0:
                await conn.execute("ROLLBACK")
                raise OrderError(
                    "Puoi diminuire solo le quantità che hai inserito tu",
                    status_code=403,
                )

            if alloc_row["quantity"] == 1:
                await conn.execute(
                    "DELETE FROM item_allocations WHERE id = ?", (alloc_row["id"],)
                )
            else:
                await conn.execute(
                    """
                    UPDATE item_allocations
                    SET quantity = quantity - 1, user_name = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (user_name, now, alloc_row["id"]),
                )

            # Remove the product row if nobody has remaining units for it
            rem_cur = await conn.execute(
                "SELECT COUNT(*) AS cnt FROM item_allocations WHERE item_id = ?",
                (item_id,),
            )
            rem_row = await rem_cur.fetchone()
            if rem_row and rem_row["cnt"] == 0:
                await conn.execute("DELETE FROM order_items WHERE id = ?", (item_id,))

            await conn.execute(
                "UPDATE orders SET updated_by = ?, updated_at = ? WHERE id = ?",
                (user_name, now, row["order_id"]),
            )
            await conn.execute(
                """
                INSERT INTO audit_log (order_id, item_id, product_label, user_name, action, delta, created_at)
                VALUES (?, ?, ?, ?, 'decrement', -1, ?)
                """,
                (row["order_id"], item_id, row["product_label"], user_name, now),
            )
            await conn.execute("COMMIT")
        except OrderError:
            raise
        except Exception:
            await conn.execute("ROLLBACK")
            raise
        return await _fetch_order_detail(conn, order_date)


async def update_item_price(
    order_date: str,
    item_id: int,
    unit_price_cents: Optional[int],
    user_name: str,
    db_path: Optional[Path] = None,
) -> OrderDetailOut:
    """Update or clear unit price for an existing product in an open order."""
    now = utc_now_iso()
    async with get_connection(db_path) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            cur = await conn.execute(
                """
                SELECT o.id AS order_id, o.is_closed, oi.product_label
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                WHERE o.order_date = ? AND oi.id = ?
                """,
                (order_date, item_id),
            )
            row = await cur.fetchone()
            if not row:
                await conn.execute("ROLLBACK")
                raise OrderError("Prodotto non trovato in questo ordine", status_code=404)
            if row["is_closed"]:
                await conn.execute("ROLLBACK")
                raise OrderError(
                    "L'ordine è chiuso: riaprilo per modificare i prezzi",
                    status_code=409,
                )

            await conn.execute(
                "UPDATE order_items SET unit_price_cents = ? WHERE id = ?",
                (unit_price_cents, item_id),
            )
            await conn.execute(
                "UPDATE orders SET updated_by = ?, updated_at = ? WHERE id = ?",
                (user_name, now, row["order_id"]),
            )
            await conn.execute(
                """
                INSERT INTO audit_log (order_id, item_id, product_label, user_name, action, delta, created_at)
                VALUES (?, ?, ?, ?, 'update_price', ?, ?)
                """,
                (
                    row["order_id"],
                    item_id,
                    row["product_label"],
                    user_name,
                    unit_price_cents if unit_price_cents is not None else -1,
                    now,
                ),
            )
            await conn.execute("COMMIT")
        except OrderError:
            raise
        except Exception:
            await conn.execute("ROLLBACK")
            raise
        return await _fetch_order_detail(conn, order_date)
