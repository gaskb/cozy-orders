"""Application configuration and version constants."""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "Cozy Orders"
APP_VERSION = "1.0.1"
UI_VERSION = "1.0.1"
API_VERSION = "1.0.0"


def get_data_dir() -> Path:
    """Return the configured data directory, creating it if needed."""
    data_dir = Path(os.getenv("DATA_DIR", "./data")).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_db_path() -> Path:
    """Return the SQLite database file path."""
    override = os.getenv("COZY_ORDERS_DB_PATH")
    if override:
        db_path = Path(override).resolve()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return db_path
    return get_data_dir() / "cozy_orders.db"
