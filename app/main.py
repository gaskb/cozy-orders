"""FastAPI entrypoint for Cozy Orders."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import API_VERSION, APP_NAME, APP_VERSION, UI_VERSION
from app.db import (
    OrderError,
    add_order_item,
    create_order,
    decrement_item,
    get_order_detail,
    increment_item,
    init_db,
    list_orders,
    update_order,
)
from app.schemas import (
    ItemAddRequest,
    ItemDeltaRequest,
    OrderCreateRequest,
    OrderDetailOut,
    OrderSummaryOut,
    OrderUpdateRequest,
    _validate_iso_date,
)

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await init_db()
    yield


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.exception_handler(OrderError)
async def order_error_handler(_request: Request, exc: OrderError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.get("/health")
async def health() -> dict[str, str]:
    return {
        "status": "ok",
        "app": APP_NAME,
        "version": APP_VERSION,
        "api_version": API_VERSION,
        "ui_version": UI_VERSION,
    }


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "app_name": APP_NAME,
            "ui_version": UI_VERSION,
            "api_version": API_VERSION,
        },
    )


def _format_summary_text(order: OrderDetailOut) -> str:
    """Build a clean plain-text summary for a specific order date."""
    header = f"{order.title} — {order.order_date}" if order.title else f"Ordine del {order.order_date}"
    lines = [header]
    if order.is_closed:
        lines.append("[ORDINE CHIUSO]")
    if order.menu_url:
        lines.append(f"Menu / Info: {order.menu_url}")
    lines.append("")

    if not order.items:
        lines.append("(Nessun prodotto inserito)")
        return "\n".join(lines)

    lines.append("RIEPILOGO PRODOTTI")
    lines.append("-" * 28)
    for item in order.items:
        lines.append(f"- {item.product_label}  x{item.total_quantity}")

    lines.append("")
    lines.append(
        f"Totale pezzi: {order.total_quantity}  |  Partecipanti: {len(order.participants)}"
    )

    if order.participants:
        lines.append("")
        lines.append("DETTAGLIO PER PERSONA")
        lines.append("-" * 28)
        for p in order.participants:
            user_items = []
            for item in order.items:
                for alloc in item.allocations:
                    if alloc.user_key == p.user_key:
                        user_items.append(f"{item.product_label} x{alloc.quantity}")
            lines.append(f"{p.user_name} ({p.total_quantity} pz): " + ", ".join(user_items))

    return "\n".join(lines)


@app.get("/orders/{order_date}/riepilogo", response_model=None)
async def order_summary_page(
    request: Request,
    order_date: str,
    format: str = Query("html", pattern="^(html|text)$"),
) -> Response:
    try:
        valid_date = _validate_iso_date(order_date)
    except ValueError as exc:
        raise OrderError(str(exc), status_code=422) from exc

    order = await get_order_detail(valid_date)
    summary_text = _format_summary_text(order)

    if format == "text":
        return PlainTextResponse(content=summary_text, media_type="text/plain; charset=utf-8")

    return TEMPLATES.TemplateResponse(
        request=request,
        name="summary.html",
        context={
            "app_name": APP_NAME,
            "order": order,
            "summary_text": summary_text,
        },
    )


@app.get("/api/orders", response_model=list[OrderSummaryOut])
async def api_list_orders() -> list[OrderSummaryOut]:
    return await list_orders()


@app.post("/api/orders", response_model=OrderDetailOut, status_code=201)
async def api_create_order(payload: OrderCreateRequest) -> OrderDetailOut:
    return await create_order(
        order_date=payload.order_date,
        title=payload.title,
        menu_url=payload.menu_url,
        user_name=payload.user_name,
    )


@app.get("/api/orders/{order_date}", response_model=OrderDetailOut)
async def api_get_order(order_date: str) -> OrderDetailOut:
    try:
        valid_date = _validate_iso_date(order_date)
    except ValueError as exc:
        raise OrderError(str(exc), status_code=422) from exc
    return await get_order_detail(valid_date)


@app.patch("/api/orders/{order_date}", response_model=OrderDetailOut)
async def api_update_order(order_date: str, payload: OrderUpdateRequest) -> OrderDetailOut:
    try:
        valid_date = _validate_iso_date(order_date)
    except ValueError as exc:
        raise OrderError(str(exc), status_code=422) from exc
    return await update_order(
        order_date=valid_date,
        user_name=payload.user_name,
        title=payload.title,
        menu_url=payload.menu_url,
        is_closed=payload.is_closed,
    )


@app.post("/api/orders/{order_date}/items", response_model=OrderDetailOut)
async def api_add_item(order_date: str, payload: ItemAddRequest) -> OrderDetailOut:
    try:
        valid_date = _validate_iso_date(order_date)
    except ValueError as exc:
        raise OrderError(str(exc), status_code=422) from exc
    return await add_order_item(
        order_date=valid_date,
        product=payload.product,
        quantity=payload.quantity,
        user_name=payload.user_name,
        title=payload.title,
    )


@app.post("/api/orders/{order_date}/items/{item_id}/increment", response_model=OrderDetailOut)
async def api_increment_item(
    order_date: str, item_id: int, payload: ItemDeltaRequest
) -> OrderDetailOut:
    try:
        valid_date = _validate_iso_date(order_date)
    except ValueError as exc:
        raise OrderError(str(exc), status_code=422) from exc
    return await increment_item(
        order_date=valid_date,
        item_id=item_id,
        user_name=payload.user_name,
    )


@app.post("/api/orders/{order_date}/items/{item_id}/decrement", response_model=OrderDetailOut)
async def api_decrement_item(
    order_date: str, item_id: int, payload: ItemDeltaRequest
) -> OrderDetailOut:
    try:
        valid_date = _validate_iso_date(order_date)
    except ValueError as exc:
        raise OrderError(str(exc), status_code=422) from exc
    return await decrement_item(
        order_date=valid_date,
        item_id=item_id,
        user_name=payload.user_name,
    )
