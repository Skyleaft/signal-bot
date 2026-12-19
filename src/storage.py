"""SQLite persistence for user watchlists, price alerts, and daily report channels."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PriceAlert:
    """Represents a user price alert."""

    id: int
    user_id: int
    channel_id: int
    symbol: str
    target_price: float
    condition: str  # "above" or "below"


class BotStorage:
    """Lightweight SQLite storage wrapper for bot state."""

    def __init__(self, db_path: str = "data/bot.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS watchlists (
                    user_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, symbol)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    target_price REAL NOT NULL,
                    condition TEXT NOT NULL CHECK(condition IN ('above', 'below')),
                    triggered INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS guild_settings (
                    guild_id INTEGER PRIMARY KEY,
                    daily_channel_id INTEGER
                )
                """
            )

    def close(self) -> None:
        self._conn.close()

    # --- Watchlist ---
    def add_watchlist(self, user_id: int, symbol: str) -> bool:
        """Add symbol to user's watchlist. Returns True if newly added."""
        with self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO watchlists (user_id, symbol) VALUES (?, ?)",
                (user_id, symbol),
            )
            return cur.rowcount > 0

    def remove_watchlist(self, user_id: int, symbol: str) -> bool:
        """Remove symbol from user's watchlist. Returns True if removed."""
        with self._conn:
            cur = self._conn.execute(
                "DELETE FROM watchlists WHERE user_id = ? AND symbol = ?",
                (user_id, symbol),
            )
            return cur.rowcount > 0

    def get_watchlist(self, user_id: int) -> list[str]:
        """Return sorted list of symbols in user's watchlist."""
        rows = self._conn.execute(
            "SELECT symbol FROM watchlists WHERE user_id = ? ORDER BY symbol ASC",
            (user_id,),
        ).fetchall()
        return [str(r["symbol"]) for r in rows]

    # --- Price Alerts ---
    def add_alert(
        self,
        user_id: int,
        channel_id: int,
        symbol: str,
        target_price: float,
        condition: str,
    ) -> int:
        """Create a new price alert and return its ID."""
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO alerts (user_id, channel_id, symbol, target_price, condition)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, channel_id, symbol, target_price, condition),
            )
            return int(cur.lastrowid)

    def get_user_alerts(self, user_id: int) -> list[PriceAlert]:
        """Return active alerts for a specific user."""
        rows = self._conn.execute(
            """
            SELECT id, user_id, channel_id, symbol, target_price, condition
            FROM alerts
            WHERE user_id = ? AND triggered = 0
            ORDER BY id ASC
            """,
            (user_id,),
        ).fetchall()
        return [
            PriceAlert(
                id=int(r["id"]),
                user_id=int(r["user_id"]),
                channel_id=int(r["channel_id"]),
                symbol=str(r["symbol"]),
                target_price=float(r["target_price"]),
                condition=str(r["condition"]),
            )
            for r in rows
        ]

    def get_active_alerts(self) -> list[PriceAlert]:
        """Return all untriggered alerts across all users."""
        rows = self._conn.execute(
            """
            SELECT id, user_id, channel_id, symbol, target_price, condition
            FROM alerts
            WHERE triggered = 0
            ORDER BY id ASC
            """
        ).fetchall()
        return [
            PriceAlert(
                id=int(r["id"]),
                user_id=int(r["user_id"]),
                channel_id=int(r["channel_id"]),
                symbol=str(r["symbol"]),
                target_price=float(r["target_price"]),
                condition=str(r["condition"]),
            )
            for r in rows
        ]

    def delete_alert(self, alert_id: int, user_id: int) -> bool:
        """Delete an alert owned by user_id."""
        with self._conn:
            cur = self._conn.execute(
                "DELETE FROM alerts WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            )
            return cur.rowcount > 0

    def mark_alert_triggered(self, alert_id: int) -> None:
        """Mark an alert as triggered."""
        with self._conn:
            self._conn.execute(
                "UPDATE alerts SET triggered = 1 WHERE id = ?",
                (alert_id,),
            )

    # --- Daily Summary Channels ---
    def set_daily_channel(self, guild_id: int, channel_id: int | None) -> None:
        """Set or clear the daily summary channel for a guild."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO guild_settings (guild_id, daily_channel_id)
                VALUES (?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET daily_channel_id = excluded.daily_channel_id
                """,
                (guild_id, channel_id),
            )

    def get_daily_channels(self) -> list[int]:
        """Return all configured daily summary channel IDs."""
        rows = self._conn.execute(
            "SELECT daily_channel_id FROM guild_settings WHERE daily_channel_id IS NOT NULL"
        ).fetchall()
        return [int(r["daily_channel_id"]) for r in rows]
