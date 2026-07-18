"""Self-tuning module: adjusts filter thresholds based on trade performance.

Design principles:
- Conservative: small adjustments, hard floors/ceilings, 20+ trades required
- Transparent: every adjustment logged with reasoning
- Reversible: tuning lives in DB, reset by deleting tuning rows
- Safe: pause mechanism for losing streaks
"""
import logging
from datetime import datetime, timedelta, timezone

from src import config

logger = logging.getLogger(__name__)

# ── Tuning bounds (hard floors/ceilings) ─────────────────────
MIN_EDGE_FLOOR = 0.08
MIN_EDGE_CEILING = 0.18
MIN_CONFIDENCE_FLOOR = 0.50
MIN_CONFIDENCE_CEILING = 0.75

# ── Tuning cadence controls ───────────────────────────────────
MIN_TRADES_BEFORE_TUNING = 20     # need at least this many settled trades
MIN_NEW_TRADES_SINCE_LAST = 10    # re-tune only after 10+ new trades since last adj
RECENT_WINDOW = 30                # evaluate last N settled trades

# ── Win-rate thresholds ────────────────────────────────────────
WIN_RATE_TOO_LOW = 0.45    # tighten filters if below this
WIN_RATE_TOO_HIGH = 0.65   # loosen filters if above this

# ── Adjustment step sizes ──────────────────────────────────────
EDGE_STEP = 0.01
CONFIDENCE_STEP = 0.02

# ── Losing streak pause ────────────────────────────────────────
LOSING_STREAK_LENGTH = 5          # consecutive losses to trigger pause
PAUSE_DURATION_HOURS = 24


def get_tuned_thresholds(store) -> dict:
    """Return current effective thresholds (autotuned values or config defaults).

    Args:
        store: StateStore instance

    Returns:
        dict with keys: MIN_EDGE, MIN_CONFIDENCE
    """
    min_edge = store.get_current_tuning("MIN_EDGE")
    min_confidence = store.get_current_tuning("MIN_CONFIDENCE")
    return {
        "MIN_EDGE": min_edge if min_edge is not None else config.MIN_EDGE,
        "MIN_CONFIDENCE": (
            min_confidence if min_confidence is not None else config.MIN_CONFIDENCE
        ),
    }


def update_tuning(store) -> dict:
    """Inspect recent trades and possibly adjust thresholds.

    Called after each scan. Only tunes when:
    - At least MIN_TRADES_BEFORE_TUNING settled trades exist
    - At least MIN_NEW_TRADES_SINCE_LAST new trades since last adjustment

    Returns:
        dict summarizing any changes made (empty dict if no change)
    """
    total_settled = store.count_settled_trades()
    if total_settled < MIN_TRADES_BEFORE_TUNING:
        logger.debug(
            "Autotune: only %d settled trades, need %d before tuning",
            total_settled, MIN_TRADES_BEFORE_TUNING,
        )
        return {}

    # Check how many trades have occurred since last tuning event
    history = store.get_tuning_history()
    last_trades_analyzed = history[0]["trades_analyzed"] if history else 0
    new_trades_since_last = total_settled - last_trades_analyzed
    if new_trades_since_last < MIN_NEW_TRADES_SINCE_LAST:
        logger.debug(
            "Autotune: only %d new trades since last adjustment (need %d)",
            new_trades_since_last, MIN_NEW_TRADES_SINCE_LAST,
        )
        return {}

    # Evaluate recent window
    recent = store.get_recent_settled_trades(RECENT_WINDOW)
    if not recent:
        return {}

    wins = sum(1 for t in recent if t.get("result") == "win")
    total = len(recent)
    win_rate = wins / total

    # Current effective thresholds
    current = get_tuned_thresholds(store)
    min_edge = current["MIN_EDGE"]
    min_confidence = current["MIN_CONFIDENCE"]

    changes = {}

    if win_rate < WIN_RATE_TOO_LOW:
        # Tighten: losers getting through
        new_edge = min(min_edge + EDGE_STEP, MIN_EDGE_CEILING)
        new_conf = min(min_confidence + CONFIDENCE_STEP, MIN_CONFIDENCE_CEILING)
        reason = (
            f"win_rate={win_rate:.1%} < {WIN_RATE_TOO_LOW:.0%}: "
            f"loose filters letting losers through"
        )
        if new_edge != min_edge:
            store.log_tuning_change("MIN_EDGE", new_edge, reason, total_settled)
            changes["MIN_EDGE"] = {"old": min_edge, "new": new_edge}
            logger.info(
                "Autotune TIGHTEN: MIN_EDGE %.3f -> %.3f (%s)",
                min_edge, new_edge, reason,
            )
        if new_conf != min_confidence:
            store.log_tuning_change(
                "MIN_CONFIDENCE", new_conf, reason, total_settled
            )
            changes["MIN_CONFIDENCE"] = {"old": min_confidence, "new": new_conf}
            logger.info(
                "Autotune TIGHTEN: MIN_CONFIDENCE %.3f -> %.3f (%s)",
                min_confidence, new_conf, reason,
            )

    elif win_rate > WIN_RATE_TOO_HIGH:
        # Loosen: filters too strict, missing edge
        new_edge = max(min_edge - EDGE_STEP, MIN_EDGE_FLOOR)
        new_conf = max(min_confidence - CONFIDENCE_STEP, MIN_CONFIDENCE_FLOOR)
        reason = (
            f"win_rate={win_rate:.1%} > {WIN_RATE_TOO_HIGH:.0%}: "
            f"filters too strict, missing edge"
        )
        if new_edge != min_edge:
            store.log_tuning_change("MIN_EDGE", new_edge, reason, total_settled)
            changes["MIN_EDGE"] = {"old": min_edge, "new": new_edge}
            logger.info(
                "Autotune LOOSEN: MIN_EDGE %.3f -> %.3f (%s)",
                min_edge, new_edge, reason,
            )
        if new_conf != min_confidence:
            store.log_tuning_change(
                "MIN_CONFIDENCE", new_conf, reason, total_settled
            )
            changes["MIN_CONFIDENCE"] = {"old": min_confidence, "new": new_conf}
            logger.info(
                "Autotune LOOSEN: MIN_CONFIDENCE %.3f -> %.3f (%s)",
                min_confidence, new_conf, reason,
            )

    else:
        logger.debug(
            "Autotune: win_rate=%.1%% in target range [%.0f%%, %.0f%%], no change",
            win_rate * 100, WIN_RATE_TOO_LOW * 100, WIN_RATE_TOO_HIGH * 100,
        )

    if changes:
        return {
            "win_rate": win_rate,
            "trades_analyzed": total,
            "changes": changes,
        }
    return {}


def should_pause_trading(store) -> tuple:
    """Check if trading should be paused due to a losing streak.

    Returns:
        (should_pause: bool, reason: str)
    """
    # Check for an active pause log entry
    history = store.get_tuning_history()
    for entry in history:
        if entry["param_name"] == "PAUSE" and entry["param_value"] == 1.0:
            # Check if still within pause window
            logged_at = datetime.fromisoformat(entry["timestamp"])
            # Ensure timezone-aware comparison
            if logged_at.tzinfo is None:
                logged_at = logged_at.replace(tzinfo=timezone.utc)
            resume_at = logged_at + timedelta(hours=PAUSE_DURATION_HOURS)
            now = datetime.now(timezone.utc)
            if now < resume_at:
                remaining = resume_at - now
                hours_left = remaining.total_seconds() / 3600
                reason = (
                    f"Losing streak pause active: {entry['reason']}. "
                    f"Resumes in {hours_left:.1f}h"
                )
                return True, reason
            else:
                # Pause expired — log a resume entry if not already done
                resume_entries = [
                    e for e in history
                    if e["param_name"] == "PAUSE"
                    and e["param_value"] == 0.0
                    and e["id"] > entry["id"]
                ]
                if not resume_entries:
                    store.log_tuning_change(
                        "PAUSE", 0.0,
                        f"Auto-resumed after {PAUSE_DURATION_HOURS}h pause",
                        store.count_settled_trades(),
                    )
                    logger.info("Autotune: losing streak pause expired, trading resumed")
                return False, ""
        # Only check the most recent PAUSE entry
        if entry["param_name"] == "PAUSE":
            break

    # Check for new losing streak
    recent = store.get_recent_settled_trades(LOSING_STREAK_LENGTH)
    if len(recent) < LOSING_STREAK_LENGTH:
        return False, ""

    all_losses = all(t.get("result") == "loss" for t in recent)
    if not all_losses:
        return False, ""

    # New losing streak detected — log pause
    reason = (
        f"Last {LOSING_STREAK_LENGTH} settled trades all losses — "
        f"pausing for {PAUSE_DURATION_HOURS}h"
    )
    store.log_tuning_change(
        "PAUSE", 1.0, reason, store.count_settled_trades()
    )
    logger.warning("Autotune: %s", reason)
    return True, reason
