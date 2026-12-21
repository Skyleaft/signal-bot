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


@dataclass(frozen=True)
class PaperPosition:
    """Represents a user's virtual stock position in paper trading."""

    symbol: str
    lots: int
    avg_price: float


@dataclass(frozen=True)
class PaperTransaction:
    """Represents a virtual buy/sell transaction."""

    id: int
    symbol: str
    side: str  # "BUY" or "SELL"
    lots: int
    price: float
    fee: float
    total: float
    realized_pnl: float | None
    created_at: str


@dataclass(frozen=True)
class PaperPortfolio:
    """Snapshot of a user's paper trading account."""

    user_id: int
    cash: float
    initial_cash: float
    positions: list[PaperPosition]


@dataclass(frozen=True)
class PaperOrder:
    """Represents a simulated limit buy/sell order waiting for real market price."""

    id: int
    user_id: int
    channel_id: int
    symbol: str
    side: str  # "BUY" or "SELL"
    lots: int
    limit_price: float
    status: str  # "OPEN", "FILLED", "CANCELLED"
    filled_price: float | None
    created_at: str
    filled_at: str | None


@dataclass(frozen=True)
class PaperDailySnapshot:
    """End-of-day equity snapshot for a paper trading account."""

    user_id: int
    date_str: str
    equity: float
    cash: float
    market_value: float


@dataclass(frozen=True)
class JournalEntry:
    """Represents a logged trade in the user's trading journal."""

    id: int
    user_id: int
    symbol: str
    entry_price: float
    exit_price: float
    lots: int
    pnl_rp: float
    pnl_pct: float
    reason: str
    created_at: str


@dataclass(frozen=True)
class JournalStats:
    """Aggregated statistics for a user's trading journal."""

    total_trades: int
    winning_trades: int
    losing_trades: int
    breakeven_trades: int
    win_rate_pct: float
    total_pnl_rp: float
    avg_pnl_pct: float
    best_pnl_pct: float
    worst_pnl_pct: float


DEFAULT_PAPER_CASH = 100_000_000.0  # Rp 100 juta


def calculate_lots_from_modal(
    modal: float,
    price: float,
    buy_fee_pct: float = 0.15,
) -> int:
    """Calculate maximum whole IDX lots purchasable with `modal` including broker buy fee."""
    if modal <= 0 or price <= 0:
        return 0
    cost_per_lot = price * 100.0 * (1.0 + buy_fee_pct / 100.0)
    return max(0, int(modal // cost_per_lot))


def calculate_sell_lots_from_pct(owned_lots: int, pct: int) -> int:
    """Calculate whole lots to sell from `owned_lots` based on percentage (e.g. 25, 50, 75, 100)."""
    if owned_lots <= 0 or pct <= 0:
        return 0
    if pct >= 100:
        return owned_lots
    return max(1, int(owned_lots * (pct / 100.0)))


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
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_accounts (
                    user_id INTEGER PRIMARY KEY,
                    cash REAL NOT NULL,
                    initial_cash REAL NOT NULL,
                    notify_channel_id INTEGER,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            # Safe migration for existing SQLite databases created before notify_channel_id
            cols = {
                str(r["name"])
                for r in self._conn.execute("PRAGMA table_info(paper_accounts)").fetchall()
            }
            if "notify_channel_id" not in cols:
                self._conn.execute("ALTER TABLE paper_accounts ADD COLUMN notify_channel_id INTEGER")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('BUY', 'SELL')),
                    lots INTEGER NOT NULL,
                    limit_price REAL NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('OPEN', 'FILLED', 'CANCELLED')) DEFAULT 'OPEN',
                    filled_price REAL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    filled_at TIMESTAMP
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_daily_snapshots (
                    user_id INTEGER NOT NULL,
                    date_str TEXT NOT NULL,
                    equity REAL NOT NULL,
                    cash REAL NOT NULL,
                    market_value REAL NOT NULL,
                    PRIMARY KEY (user_id, date_str)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_positions (
                    user_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    lots INTEGER NOT NULL,
                    avg_price REAL NOT NULL,
                    PRIMARY KEY (user_id, symbol)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('BUY', 'SELL')),
                    lots INTEGER NOT NULL,
                    price REAL NOT NULL,
                    fee REAL NOT NULL,
                    total REAL NOT NULL,
                    realized_pnl REAL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trade_journal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    exit_price REAL NOT NULL,
                    lots INTEGER NOT NULL,
                    pnl_rp REAL NOT NULL,
                    pnl_pct REAL NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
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

    # --- Paper Trading (Simulasi) ---
    def _ensure_paper_account(self, user_id: int) -> tuple[float, float]:
        row = self._conn.execute(
            "SELECT cash, initial_cash FROM paper_accounts WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if row is not None:
            return float(row["cash"]), float(row["initial_cash"])
        self._conn.execute(
            "INSERT INTO paper_accounts (user_id, cash, initial_cash) VALUES (?, ?, ?)",
            (user_id, DEFAULT_PAPER_CASH, DEFAULT_PAPER_CASH),
        )
        return DEFAULT_PAPER_CASH, DEFAULT_PAPER_CASH

    def get_paper_portfolio(self, user_id: int) -> PaperPortfolio:
        """Return the user's paper trading cash and open positions."""
        with self._conn:
            cash, initial_cash = self._ensure_paper_account(user_id)
        rows = self._conn.execute(
            "SELECT symbol, lots, avg_price FROM paper_positions WHERE user_id = ? ORDER BY symbol ASC",
            (user_id,),
        ).fetchall()
        positions = [
            PaperPosition(symbol=str(r["symbol"]), lots=int(r["lots"]), avg_price=float(r["avg_price"]))
            for r in rows
        ]
        return PaperPortfolio(
            user_id=user_id,
            cash=cash,
            initial_cash=initial_cash,
            positions=positions,
        )

    def reset_paper_account(self, user_id: int, modal: float = DEFAULT_PAPER_CASH) -> None:
        """Reset a user's paper trading account with fresh virtual capital."""
        if modal <= 0:
            raise ValueError("Modal awal simulasi harus lebih besar dari 0.")
        with self._conn:
            self._conn.execute("DELETE FROM paper_positions WHERE user_id = ?", (user_id,))
            self._conn.execute("DELETE FROM paper_transactions WHERE user_id = ?", (user_id,))
            self._conn.execute("DELETE FROM paper_orders WHERE user_id = ?", (user_id,))
            self._conn.execute("DELETE FROM paper_daily_snapshots WHERE user_id = ?", (user_id,))
            self._conn.execute(
                """
                INSERT INTO paper_accounts (user_id, cash, initial_cash, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    cash = excluded.cash,
                    initial_cash = excluded.initial_cash,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (user_id, modal, modal),
            )

    def set_paper_notify_channel(self, user_id: int, channel_id: int | None) -> None:
        """Save the channel used for EOD paper trading summaries."""
        if channel_id is None or channel_id <= 0:
            return
        with self._conn:
            self._ensure_paper_account(user_id)
            self._conn.execute(
                "UPDATE paper_accounts SET notify_channel_id = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
                (channel_id, user_id),
            )

    def get_active_paper_accounts(self) -> list[tuple[int, int | None]]:
        """Return all paper trading accounts (user_id, notify_channel_id)."""
        rows = self._conn.execute(
            "SELECT user_id, notify_channel_id FROM paper_accounts ORDER BY user_id ASC"
        ).fetchall()
        return [
            (int(r["user_id"]), int(r["notify_channel_id"]) if r["notify_channel_id"] is not None else None)
            for r in rows
        ]

    # --- Paper Limit Orders ---
    @staticmethod
    def _row_to_order(r: sqlite3.Row) -> PaperOrder:
        return PaperOrder(
            id=int(r["id"]),
            user_id=int(r["user_id"]),
            channel_id=int(r["channel_id"]),
            symbol=str(r["symbol"]),
            side=str(r["side"]),
            lots=int(r["lots"]),
            limit_price=float(r["limit_price"]),
            status=str(r["status"]),
            filled_price=float(r["filled_price"]) if r["filled_price"] is not None else None,
            created_at=str(r["created_at"]),
            filled_at=str(r["filled_at"]) if r["filled_at"] is not None else None,
        )

    def place_limit_order(
        self,
        user_id: int,
        channel_id: int,
        symbol: str,
        side: str,
        lots: int,
        limit_price: float,
        buy_fee_pct: float = 0.15,
    ) -> PaperOrder:
        """Create an OPEN limit order (BUY or SELL) tracked against live market prices."""
        norm_side = side.strip().upper()
        if norm_side not in {"BUY", "SELL"}:
            raise ValueError("Sisi order harus BUY atau SELL.")
        if lots <= 0:
            raise ValueError("Jumlah lot harus lebih besar dari 0.")
        if limit_price <= 0:
            raise ValueError("Harga limit harus lebih besar dari 0.")

        with self._conn:
            cash, _ = self._ensure_paper_account(user_id)
            if norm_side == "BUY":
                est_cost = lots * 100 * limit_price * (1.0 + buy_fee_pct / 100.0)
                if est_cost > cash:
                    raise ValueError(
                        f"Saldo virtual tidak cukup untuk limit buy. "
                        f"Estimasi butuh Rp {est_cost:,.0f}, tersedia Rp {cash:,.0f}."
                    )
            else:
                pos = self._conn.execute(
                    "SELECT lots FROM paper_positions WHERE user_id = ? AND symbol = ?",
                    (user_id, symbol),
                ).fetchone()
                owned = int(pos["lots"]) if pos is not None else 0
                if owned < lots:
                    raise ValueError(
                        f"Lot tidak mencukupi untuk limit sell. "
                        f"Anda memiliki {owned} lot {symbol}, ingin menjual {lots} lot."
                    )

            cur = self._conn.execute(
                """
                INSERT INTO paper_orders (user_id, channel_id, symbol, side, lots, limit_price, status)
                VALUES (?, ?, ?, ?, ?, ?, 'OPEN')
                """,
                (user_id, channel_id, symbol, norm_side, lots, limit_price),
            )
            order_id = int(cur.lastrowid)
            if channel_id > 0:
                self._conn.execute(
                    "UPDATE paper_accounts SET notify_channel_id = ? WHERE user_id = ?",
                    (channel_id, user_id),
                )
            row = self._conn.execute("SELECT * FROM paper_orders WHERE id = ?", (order_id,)).fetchone()
            return self._row_to_order(row)

    def get_user_orders(
        self,
        user_id: int,
        status: str | None = "OPEN",
        limit: int = 20,
    ) -> list[PaperOrder]:
        """Return limit orders for a user, optionally filtered by status."""
        if status is None:
            rows = self._conn.execute(
                "SELECT * FROM paper_orders WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM paper_orders WHERE user_id = ? AND status = ? ORDER BY id DESC LIMIT ?",
                (user_id, status.upper(), limit),
            ).fetchall()
        return [self._row_to_order(r) for r in rows]

    def get_open_orders(self) -> list[PaperOrder]:
        """Return all OPEN limit orders across all users."""
        rows = self._conn.execute(
            "SELECT * FROM paper_orders WHERE status = 'OPEN' ORDER BY id ASC"
        ).fetchall()
        return [self._row_to_order(r) for r in rows]

    def cancel_limit_order(self, order_id: int, user_id: int) -> bool:
        """Cancel an OPEN limit order owned by user_id."""
        with self._conn:
            cur = self._conn.execute(
                """
                UPDATE paper_orders
                SET status = 'CANCELLED'
                WHERE id = ? AND user_id = ? AND status = 'OPEN'
                """,
                (order_id, user_id),
            )
            return cur.rowcount > 0

    def match_limit_orders(
        self,
        prices: dict[str, float],
    ) -> list[tuple[PaperOrder, PaperTransaction | None, str | None]]:
        """Match all OPEN limit orders against live market prices.

        BUY triggers when market price <= limit_price (fills at min(price, limit_price)).
        SELL triggers when market price >= limit_price (fills at max(price, limit_price)).
        Returns list of (updated_order, executed_tx_or_None, error_msg_or_None).
        """
        open_orders = self.get_open_orders()
        outcomes: list[tuple[PaperOrder, PaperTransaction | None, str | None]] = []

        for order in open_orders:
            mkt_price = prices.get(order.symbol)
            if mkt_price is None or mkt_price <= 0:
                continue

            triggered = (
                (order.side == "BUY" and mkt_price <= order.limit_price)
                or (order.side == "SELL" and mkt_price >= order.limit_price)
            )
            if not triggered:
                continue

            exec_price = (
                min(mkt_price, order.limit_price)
                if order.side == "BUY"
                else max(mkt_price, order.limit_price)
            )
            try:
                if order.side == "BUY":
                    tx = self.paper_buy(order.user_id, order.symbol, order.lots, exec_price)
                else:
                    tx = self.paper_sell(order.user_id, order.symbol, order.lots, exec_price)
                with self._conn:
                    self._conn.execute(
                        """
                        UPDATE paper_orders
                        SET status = 'FILLED', filled_price = ?, filled_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (exec_price, order.id),
                    )
                    row = self._conn.execute("SELECT * FROM paper_orders WHERE id = ?", (order.id,)).fetchone()
                outcomes.append((self._row_to_order(row), tx, None))
            except ValueError as exc:
                with self._conn:
                    self._conn.execute(
                        "UPDATE paper_orders SET status = 'CANCELLED' WHERE id = ?",
                        (order.id,),
                    )
                    row = self._conn.execute("SELECT * FROM paper_orders WHERE id = ?", (order.id,)).fetchone()
                outcomes.append((self._row_to_order(row), None, str(exc)))

        return outcomes

    # --- Paper Daily Snapshots ---
    def save_daily_snapshot(
        self,
        user_id: int,
        date_str: str,
        equity: float,
        cash: float,
        market_value: float,
    ) -> None:
        """Persist or update an end-of-day equity snapshot."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO paper_daily_snapshots (user_id, date_str, equity, cash, market_value)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, date_str) DO UPDATE SET
                    equity = excluded.equity,
                    cash = excluded.cash,
                    market_value = excluded.market_value
                """,
                (user_id, date_str, equity, cash, market_value),
            )

    def get_previous_snapshot(self, user_id: int, before_date_str: str) -> PaperDailySnapshot | None:
        """Return the most recent equity snapshot strictly before before_date_str."""
        row = self._conn.execute(
            """
            SELECT user_id, date_str, equity, cash, market_value
            FROM paper_daily_snapshots
            WHERE user_id = ? AND date_str < ?
            ORDER BY date_str DESC
            LIMIT 1
            """,
            (user_id, before_date_str),
        ).fetchone()
        if row is None:
            return None
        return PaperDailySnapshot(
            user_id=int(row["user_id"]),
            date_str=str(row["date_str"]),
            equity=float(row["equity"]),
            cash=float(row["cash"]),
            market_value=float(row["market_value"]),
        )

    def paper_buy(
        self,
        user_id: int,
        symbol: str,
        lots: int,
        price: float,
        fee_pct: float = 0.15,
    ) -> PaperTransaction:
        """Execute a virtual buy order (1 lot = 100 shares) including broker fee."""
        if lots <= 0:
            raise ValueError("Jumlah lot harus lebih besar dari 0.")
        if price <= 0:
            raise ValueError("Harga beli harus lebih besar dari 0.")

        gross = lots * 100 * price
        fee = gross * (fee_pct / 100.0)
        total_cost = gross + fee

        with self._conn:
            cash, _ = self._ensure_paper_account(user_id)
            if total_cost > cash:
                raise ValueError(
                    f"Saldo virtual tidak cukup. Butuh Rp {total_cost:,.0f}, tersedia Rp {cash:,.0f}."
                )

            new_cash = cash - total_cost
            self._conn.execute(
                "UPDATE paper_accounts SET cash = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
                (new_cash, user_id),
            )

            pos = self._conn.execute(
                "SELECT lots, avg_price FROM paper_positions WHERE user_id = ? AND symbol = ?",
                (user_id, symbol),
            ).fetchone()
            if pos is None:
                new_lots = lots
                new_avg = total_cost / (lots * 100)
                self._conn.execute(
                    "INSERT INTO paper_positions (user_id, symbol, lots, avg_price) VALUES (?, ?, ?, ?)",
                    (user_id, symbol, new_lots, new_avg),
                )
            else:
                old_lots = int(pos["lots"])
                old_avg = float(pos["avg_price"])
                new_lots = old_lots + lots
                new_avg = ((old_lots * 100 * old_avg) + total_cost) / (new_lots * 100)
                self._conn.execute(
                    "UPDATE paper_positions SET lots = ?, avg_price = ? WHERE user_id = ? AND symbol = ?",
                    (new_lots, new_avg, user_id, symbol),
                )

            cur = self._conn.execute(
                """
                INSERT INTO paper_transactions (user_id, symbol, side, lots, price, fee, total, realized_pnl)
                VALUES (?, ?, 'BUY', ?, ?, ?, ?, NULL)
                """,
                (user_id, symbol, lots, price, fee, total_cost),
            )
            tx_id = int(cur.lastrowid)
            row = self._conn.execute(
                "SELECT created_at FROM paper_transactions WHERE id = ?", (tx_id,)
            ).fetchone()
            created_at = str(row["created_at"]) if row else ""

        return PaperTransaction(
            id=tx_id,
            symbol=symbol,
            side="BUY",
            lots=lots,
            price=price,
            fee=fee,
            total=total_cost,
            realized_pnl=None,
            created_at=created_at,
        )

    def paper_sell(
        self,
        user_id: int,
        symbol: str,
        lots: int,
        price: float,
        fee_pct: float = 0.25,
    ) -> PaperTransaction:
        """Execute a virtual sell order (1 lot = 100 shares) including broker fee."""
        if lots <= 0:
            raise ValueError("Jumlah lot harus lebih besar dari 0.")
        if price <= 0:
            raise ValueError("Harga jual harus lebih besar dari 0.")

        gross = lots * 100 * price
        fee = gross * (fee_pct / 100.0)
        net_proceeds = gross - fee

        with self._conn:
            cash, _ = self._ensure_paper_account(user_id)
            pos = self._conn.execute(
                "SELECT lots, avg_price FROM paper_positions WHERE user_id = ? AND symbol = ?",
                (user_id, symbol),
            ).fetchone()
            if pos is None or int(pos["lots"]) < lots:
                owned = int(pos["lots"]) if pos is not None else 0
                raise ValueError(
                    f"Lot tidak mencukupi. Anda memiliki {owned} lot {symbol}, ingin menjual {lots} lot."
                )

            old_lots = int(pos["lots"])
            avg_price = float(pos["avg_price"])
            cost_basis = lots * 100 * avg_price
            realized_pnl = net_proceeds - cost_basis

            new_cash = cash + net_proceeds
            self._conn.execute(
                "UPDATE paper_accounts SET cash = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ?",
                (new_cash, user_id),
            )

            remaining = old_lots - lots
            if remaining == 0:
                self._conn.execute(
                    "DELETE FROM paper_positions WHERE user_id = ? AND symbol = ?",
                    (user_id, symbol),
                )
            else:
                self._conn.execute(
                    "UPDATE paper_positions SET lots = ? WHERE user_id = ? AND symbol = ?",
                    (remaining, user_id, symbol),
                )

            cur = self._conn.execute(
                """
                INSERT INTO paper_transactions (user_id, symbol, side, lots, price, fee, total, realized_pnl)
                VALUES (?, ?, 'SELL', ?, ?, ?, ?, ?)
                """,
                (user_id, symbol, lots, price, fee, net_proceeds, realized_pnl),
            )
            tx_id = int(cur.lastrowid)
            row = self._conn.execute(
                "SELECT created_at FROM paper_transactions WHERE id = ?", (tx_id,)
            ).fetchone()
            created_at = str(row["created_at"]) if row else ""

        return PaperTransaction(
            id=tx_id,
            symbol=symbol,
            side="SELL",
            lots=lots,
            price=price,
            fee=fee,
            total=net_proceeds,
            realized_pnl=realized_pnl,
            created_at=created_at,
        )

    def get_paper_transactions(self, user_id: int, limit: int = 10) -> list[PaperTransaction]:
        """Return recent paper trading transactions for a user."""
        rows = self._conn.execute(
            """
            SELECT id, symbol, side, lots, price, fee, total, realized_pnl, created_at
            FROM paper_transactions
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
        return [
            PaperTransaction(
                id=int(r["id"]),
                symbol=str(r["symbol"]),
                side=str(r["side"]),
                lots=int(r["lots"]),
                price=float(r["price"]),
                fee=float(r["fee"]),
                total=float(r["total"]),
                realized_pnl=float(r["realized_pnl"]) if r["realized_pnl"] is not None else None,
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    # --- Trading Journal ---
    def add_journal_entry(
        self,
        user_id: int,
        symbol: str,
        entry_price: float,
        exit_price: float,
        lots: int,
        reason: str = "",
        buy_fee_pct: float = 0.15,
        sell_fee_pct: float = 0.25,
    ) -> JournalEntry:
        """Record a completed trade in the user's journal (net of default broker fees)."""
        if entry_price <= 0 or exit_price <= 0 or lots <= 0:
            raise ValueError("Harga beli, harga jual, dan lot harus lebih besar dari 0.")

        gross_buy = lots * 100 * entry_price
        gross_sell = lots * 100 * exit_price
        net_buy = gross_buy * (1.0 + buy_fee_pct / 100.0)
        net_sell = gross_sell * (1.0 - sell_fee_pct / 100.0)
        pnl_rp = net_sell - net_buy
        pnl_pct = (pnl_rp / net_buy * 100.0) if net_buy > 0 else 0.0
        clean_reason = reason.strip()[:300]

        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO trade_journal
                    (user_id, symbol, entry_price, exit_price, lots, pnl_rp, pnl_pct, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, symbol, entry_price, exit_price, lots, pnl_rp, pnl_pct, clean_reason),
            )
            entry_id = int(cur.lastrowid)
            row = self._conn.execute(
                "SELECT created_at FROM trade_journal WHERE id = ?", (entry_id,)
            ).fetchone()
            created_at = str(row["created_at"]) if row else ""

        return JournalEntry(
            id=entry_id,
            user_id=user_id,
            symbol=symbol,
            entry_price=entry_price,
            exit_price=exit_price,
            lots=lots,
            pnl_rp=pnl_rp,
            pnl_pct=pnl_pct,
            reason=clean_reason,
            created_at=created_at,
        )

    def get_journal_entries(self, user_id: int, limit: int = 10) -> list[JournalEntry]:
        """Return recent journal entries for a user."""
        rows = self._conn.execute(
            """
            SELECT id, user_id, symbol, entry_price, exit_price, lots, pnl_rp, pnl_pct, reason, created_at
            FROM trade_journal
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
        return [
            JournalEntry(
                id=int(r["id"]),
                user_id=int(r["user_id"]),
                symbol=str(r["symbol"]),
                entry_price=float(r["entry_price"]),
                exit_price=float(r["exit_price"]),
                lots=int(r["lots"]),
                pnl_rp=float(r["pnl_rp"]),
                pnl_pct=float(r["pnl_pct"]),
                reason=str(r["reason"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    def delete_journal_entry(self, entry_id: int, user_id: int) -> bool:
        """Delete a journal entry owned by user_id."""
        with self._conn:
            cur = self._conn.execute(
                "DELETE FROM trade_journal WHERE id = ? AND user_id = ?",
                (entry_id, user_id),
            )
            return cur.rowcount > 0

    def get_journal_stats(self, user_id: int) -> JournalStats:
        """Compute win rate and P&L statistics from a user's trading journal."""
        rows = self._conn.execute(
            "SELECT pnl_rp, pnl_pct FROM trade_journal WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        if not rows:
            return JournalStats(
                total_trades=0,
                winning_trades=0,
                losing_trades=0,
                breakeven_trades=0,
                win_rate_pct=0.0,
                total_pnl_rp=0.0,
                avg_pnl_pct=0.0,
                best_pnl_pct=0.0,
                worst_pnl_pct=0.0,
            )

        pnls_rp = [float(r["pnl_rp"]) for r in rows]
        pnls_pct = [float(r["pnl_pct"]) for r in rows]
        total = len(rows)
        wins = sum(1 for p in pnls_rp if p > 0)
        losses = sum(1 for p in pnls_rp if p < 0)
        be = total - wins - losses
        return JournalStats(
            total_trades=total,
            winning_trades=wins,
            losing_trades=losses,
            breakeven_trades=be,
            win_rate_pct=(wins / total) * 100.0,
            total_pnl_rp=sum(pnls_rp),
            avg_pnl_pct=sum(pnls_pct) / total,
            best_pnl_pct=max(pnls_pct),
            worst_pnl_pct=min(pnls_pct),
        )
