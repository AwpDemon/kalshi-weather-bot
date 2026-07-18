"""SQLite persistence for trades, positions, and calibration residuals."""
import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from typing import List, Optional

logger = logging.getLogger(__name__)


SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    ticker TEXT NOT NULL,
    event_ticker TEXT NOT NULL,
    city_key TEXT NOT NULL,
    target_date TEXT NOT NULL,
    threshold_f REAL NOT NULL,
    direction TEXT NOT NULL,
    side TEXT NOT NULL,
    contracts INTEGER NOT NULL,
    entry_price REAL NOT NULL,
    cost REAL NOT NULL,
    model_prob REAL NOT NULL,
    market_prob REAL NOT NULL,
    edge REAL NOT NULL,
    confidence REAL NOT NULL,
    kelly_fraction REAL NOT NULL,
    size_fraction REAL NOT NULL,
    paper INTEGER NOT NULL,
    order_id TEXT,
    status TEXT NOT NULL,
    result TEXT,           -- "win" | "loss" | null
    actual_high REAL,
    pnl REAL,
    settled_at TEXT,
    error TEXT
);

CREATE INDEX IF NOT EXISTS idx_trades_ticker ON trades(ticker);
CREATE INDEX IF NOT EXISTS idx_trades_status ON trades(status);
CREATE INDEX IF NOT EXISTS idx_trades_target_date ON trades(target_date);

CREATE TABLE IF NOT EXISTS residuals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    city_key TEXT NOT NULL,
    target_date TEXT NOT NULL,
    season TEXT NOT NULL,
    predicted REAL NOT NULL,
    actual REAL NOT NULL,
    residual REAL NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_residuals_city_season ON residuals(city_key, season);
CREATE INDEX IF NOT EXISTS idx_residuals_date ON residuals(target_date);
CREATE UNIQUE INDEX IF NOT EXISTS idx_residuals_unique
    ON residuals(city_key, target_date);

CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    contracts_scanned INTEGER NOT NULL,
    signals_generated INTEGER NOT NULL,
    passes_filter INTEGER NOT NULL,
    trades_placed INTEGER NOT NULL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS tuning (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    param_name TEXT NOT NULL,
    param_value REAL NOT NULL,
    reason TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    trades_analyzed INTEGER NOT NULL
);
"""


class StateStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._init_schema()

    def _init_schema(self):
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ── Trades ─────────────────────────────────────────────────
    def insert_trade(self, record: dict) -> int:
        cols = [
            "timestamp", "ticker", "event_ticker", "city_key", "target_date",
            "threshold_f", "direction", "side", "contracts", "entry_price",
            "cost", "model_prob", "market_prob", "edge", "confidence",
            "kelly_fraction", "size_fraction", "paper", "order_id", "status", "error",
        ]
        vals = []
        for k in cols:
            v = record.get(k)
            if k == "paper":
                v = 1 if v else 0
            vals.append(v)
        placeholders = ", ".join("?" * len(cols))
        col_names = ", ".join(cols)
        with self._conn() as c:
            cur = c.execute(
                f"INSERT INTO trades ({col_names}) VALUES ({placeholders})",
                vals,
            )
            return cur.lastrowid

    def update_trade_settlement(
        self,
        trade_id: int,
        result: str,
        actual_high: float,
        pnl: float,
    ):
        with self._conn() as c:
            c.execute(
                """UPDATE trades
                   SET result=?, actual_high=?, pnl=?, status='settled',
                       settled_at=?
                   WHERE id=?""",
                (result, actual_high, pnl,
                 datetime.now(timezone.utc).isoformat(), trade_id),
            )

    def get_open_trades(self, paper: Optional[bool] = None) -> List[dict]:
        """Return trades that have not yet settled."""
        q = "SELECT * FROM trades WHERE status NOT IN ('settled', 'failed')"
        params: list = []
        if paper is not None:
            q += " AND paper = ?"
            params.append(1 if paper else 0)
        with self._conn() as c:
            rows = c.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def get_active_tickers(self) -> set:
        """Tickers we already have an unsettled position on."""
        with self._conn() as c:
            rows = c.execute(
                "SELECT DISTINCT ticker FROM trades WHERE status NOT IN ('settled', 'failed')"
            ).fetchall()
        return {r["ticker"] for r in rows}

    def get_active_event_tickers(self) -> set:
        """Event tickers (bracket groups) we already have a position on."""
        with self._conn() as c:
            rows = c.execute(
                "SELECT DISTINCT event_ticker FROM trades WHERE status NOT IN ('settled', 'failed')"
            ).fetchall()
        return {r["event_ticker"] for r in rows}

    def count_open_positions(self, paper: Optional[bool] = None) -> int:
        q = "SELECT COUNT(*) as n FROM trades WHERE status NOT IN ('settled', 'failed')"
        params: list = []
        if paper is not None:
            q += " AND paper = ?"
            params.append(1 if paper else 0)
        with self._conn() as c:
            row = c.execute(q, params).fetchone()
        return row["n"] if row else 0

    def get_trades_since(self, since: datetime, paper: Optional[bool] = None) -> List[dict]:
        q = "SELECT * FROM trades WHERE timestamp >= ?"
        params: list = [since.isoformat()]
        if paper is not None:
            q += " AND paper = ?"
            params.append(1 if paper else 0)
        q += " ORDER BY timestamp DESC"
        with self._conn() as c:
            rows = c.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def get_pnl_summary(self, paper: Optional[bool] = None) -> dict:
        q = """SELECT
                 COUNT(*) as total,
                 SUM(CASE WHEN result='win' THEN 1 ELSE 0 END) as wins,
                 SUM(CASE WHEN result='loss' THEN 1 ELSE 0 END) as losses,
                 COALESCE(SUM(pnl), 0) as total_pnl,
                 COALESCE(SUM(cost), 0) as total_deployed
               FROM trades
               WHERE status='settled'"""
        params: list = []
        if paper is not None:
            q += " AND paper = ?"
            params.append(1 if paper else 0)
        with self._conn() as c:
            row = c.execute(q, params).fetchone()
        return dict(row) if row else {}

    # ── Residuals (calibration data) ───────────────────────────
    def insert_residual(
        self,
        city_key: str,
        target_date: date,
        season: str,
        predicted: float,
        actual: float,
        residual: float,
    ):
        with self._conn() as c:
            c.execute(
                """INSERT OR REPLACE INTO residuals
                   (city_key, target_date, season, predicted, actual, residual, recorded_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (city_key, target_date.isoformat(), season,
                 predicted, actual, residual,
                 datetime.now(timezone.utc).isoformat()),
            )

    def get_residuals(
        self,
        city_key: str,
        season: str,
        since: date,
    ) -> List[float]:
        with self._conn() as c:
            rows = c.execute(
                """SELECT residual FROM residuals
                   WHERE city_key=? AND season=? AND target_date >= ?
                   ORDER BY target_date DESC""",
                (city_key, season, since.isoformat()),
            ).fetchall()
        return [r["residual"] for r in rows]

    def count_residuals(self, city_key: str) -> int:
        with self._conn() as c:
            row = c.execute(
                "SELECT COUNT(*) as n FROM residuals WHERE city_key=?",
                (city_key,),
            ).fetchone()
        return row["n"] if row else 0

    # ── Tuning (autotune history) ──────────────────────────────
    def get_current_tuning(self, param_name: str) -> Optional[float]:
        """Return the latest tuned value for a param, or None if never tuned."""
        with self._conn() as c:
            row = c.execute(
                """SELECT param_value FROM tuning
                   WHERE param_name=?
                   ORDER BY id DESC LIMIT 1""",
                (param_name,),
            ).fetchone()
        return row["param_value"] if row else None

    def log_tuning_change(
        self,
        param_name: str,
        value: float,
        reason: str,
        trades_analyzed: int,
    ):
        """Insert a tuning change record."""
        with self._conn() as c:
            c.execute(
                """INSERT INTO tuning
                   (param_name, param_value, reason, timestamp, trades_analyzed)
                   VALUES (?, ?, ?, ?, ?)""",
                (param_name, value, reason,
                 datetime.now(timezone.utc).isoformat(), trades_analyzed),
            )

    def get_tuning_history(self) -> List[dict]:
        """Return all tuning changes, newest first."""
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM tuning ORDER BY id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_recent_settled_trades(
        self, n: int, paper: Optional[bool] = None
    ) -> List[dict]:
        """Return the N most recently settled trades."""
        q = "SELECT * FROM trades WHERE status='settled'"
        params: list = []
        if paper is not None:
            q += " AND paper = ?"
            params.append(1 if paper else 0)
        q += " ORDER BY settled_at DESC LIMIT ?"
        params.append(n)
        with self._conn() as c:
            rows = c.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def count_settled_trades(self, paper: Optional[bool] = None) -> int:
        """Return total count of settled trades."""
        q = "SELECT COUNT(*) as n FROM trades WHERE status='settled'"
        params: list = []
        if paper is not None:
            q += " AND paper = ?"
            params.append(1 if paper else 0)
        with self._conn() as c:
            row = c.execute(q, params).fetchone()
        return row["n"] if row else 0

    # ── Scans (operational metrics) ───────────────────────────
    def log_scan(
        self,
        contracts_scanned: int,
        signals_generated: int,
        passes_filter: int,
        trades_placed: int,
        notes: str = "",
    ):
        with self._conn() as c:
            c.execute(
                """INSERT INTO scans
                   (timestamp, contracts_scanned, signals_generated,
                    passes_filter, trades_placed, notes)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (datetime.now(timezone.utc).isoformat(), contracts_scanned,
                 signals_generated, passes_filter, trades_placed, notes),
            )
