"""Pydantic v2 request and response schemas for Cozy Orders."""

from __future__ import annotations

import re
from datetime import date
from typing import Optional

from pydantic import BaseModel, Field, field_validator

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean_text(value: str, field_name: str, max_len: int) -> str:
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        raise ValueError(f"{field_name} non può essere vuoto")
    if len(cleaned) > max_len:
        raise ValueError(f"{field_name} supera la lunghezza massima ({max_len})")
    return cleaned


def _validate_iso_date(value: str) -> str:
    v = value.strip()
    if not DATE_RE.match(v):
        raise ValueError("La data deve essere nel formato YYYY-MM-DD")
    date.fromisoformat(v)
    return v


class OrderCreateRequest(BaseModel):
    order_date: str = Field(..., description="Data ordine in formato YYYY-MM-DD")
    title: str = Field("", max_length=120)
    menu_url: str = Field("", max_length=500)
    user_name: str = Field(..., min_length=1, max_length=60)

    @field_validator("order_date")
    @classmethod
    def check_date(cls, v: str) -> str:
        return _validate_iso_date(v)

    @field_validator("user_name")
    @classmethod
    def check_user(cls, v: str) -> str:
        return _clean_text(v, "Il nome utente", 60)

    @field_validator("title")
    @classmethod
    def check_title(cls, v: str) -> str:
        return " ".join(v.strip().split())[:120]

    @field_validator("menu_url")
    @classmethod
    def check_menu_url(cls, v: str) -> str:
        cleaned = v.strip()
        if cleaned and not cleaned.startswith(("http://", "https://", "tel:")):
            # Allow plain text notes like phone numbers or URLs without scheme
            return cleaned[:500]
        return cleaned[:500]


class OrderUpdateRequest(BaseModel):
    title: Optional[str] = Field(None, max_length=120)
    menu_url: Optional[str] = Field(None, max_length=500)
    is_closed: Optional[bool] = None
    user_name: str = Field(..., min_length=1, max_length=60)

    @field_validator("user_name")
    @classmethod
    def check_user(cls, v: str) -> str:
        return _clean_text(v, "Il nome utente", 60)

    @field_validator("title")
    @classmethod
    def check_title(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return " ".join(v.strip().split())[:120]

    @field_validator("menu_url")
    @classmethod
    def check_menu_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return v.strip()[:500]


class ItemAddRequest(BaseModel):
    product: str = Field(..., min_length=1, max_length=120)
    quantity: int = Field(1, ge=1, le=999)
    user_name: str = Field(..., min_length=1, max_length=60)
    title: Optional[str] = Field(None, max_length=120)

    @field_validator("product")
    @classmethod
    def check_product(cls, v: str) -> str:
        return _clean_text(v, "Il prodotto", 120)

    @field_validator("user_name")
    @classmethod
    def check_user(cls, v: str) -> str:
        return _clean_text(v, "Il nome utente", 60)

    @field_validator("title")
    @classmethod
    def check_title(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return " ".join(v.strip().split())[:120]


class ItemDeltaRequest(BaseModel):
    user_name: str = Field(..., min_length=1, max_length=60)

    @field_validator("user_name")
    @classmethod
    def check_user(cls, v: str) -> str:
        return _clean_text(v, "Il nome utente", 60)


class AllocationOut(BaseModel):
    user_key: str
    user_name: str
    quantity: int


class ParticipantOut(BaseModel):
    user_key: str
    user_name: str
    total_quantity: int


class OrderItemOut(BaseModel):
    id: int
    product_key: str
    product_label: str
    total_quantity: int
    created_by: str
    allocations: list[AllocationOut]


class ActivityOut(BaseModel):
    id: int
    user_name: str
    action: str
    product_label: str
    delta: int
    created_at: str


class OrderSummaryOut(BaseModel):
    id: int
    order_date: str
    title: str
    menu_url: str
    is_closed: bool
    participant_count: int
    total_quantity: int
    participants: list[str]
    created_by: str
    updated_by: str
    updated_at: str


class OrderDetailOut(BaseModel):
    id: int
    order_date: str
    title: str
    menu_url: str
    is_closed: bool
    created_by: str
    updated_by: str
    created_at: str
    updated_at: str
    total_quantity: int
    participants: list[ParticipantOut]
    items: list[OrderItemOut]
    recent_activity: list[ActivityOut]
