"""
Who may use the reader.

Saasefy's own edge functions send the header `x-bridge-key` (their secret
BRIDGE_KEY). Only the key's SHA-256 is kept here, so this public repository
never holds the key itself.

Two modes:
  - watching (ENFORCE False): every request is served as before; the counts
    below show whether the real callers already send the key;
  - enforcing (ENFORCE True, or BRIDGE_ENFORCE=1 on the server): /extract
    without the right key gets 401. /, /health and /bridge-stats stay open.
"""

import hashlib
import hmac
import os
import time

KEY_SHA256 = "97e9ca5c793788d60f269493a0a164906a86d9e2e903f6cc4ce811c12c8c907d"

# Flip to True once /bridge-stats shows the real callers sending the key.
ENFORCE = False

_stats = {"since": time.time(), "with_key": 0, "without_key": 0, "wrong_key": 0, "refused": 0, "last_without_key": None}


def enforcing() -> bool:
    return ENFORCE or os.getenv("BRIDGE_ENFORCE", "") == "1"


def allows(header_value) -> bool:
    """Counts the request and says whether it may go on."""
    if not header_value:
        _stats["without_key"] += 1
        _stats["last_without_key"] = time.time()
        ok = False
    else:
        digest = hashlib.sha256(header_value.encode("utf-8")).hexdigest()
        ok = hmac.compare_digest(digest, KEY_SHA256)
        _stats["with_key" if ok else "wrong_key"] += 1
    if ok or not enforcing():
        return True
    _stats["refused"] += 1
    return False


def key_ok(header_value) -> bool:
    """True for Saasefy's key (no counting): unlocks test-only options."""
    if not header_value:
        return False
    return hmac.compare_digest(hashlib.sha256(header_value.encode("utf-8")).hexdigest(), KEY_SHA256)


_usage = {}


def note_usage(result: dict):
    """Adds one reading's tokens and cost (as OpenRouter reports them) to its model's totals."""
    try:
        u = result.get("usage") or {}
        m = _usage.setdefault(result.get("model") or "?", {"readings": 0, "input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0, "cost_usd": 0.0})
        m["readings"] += 1
        m["input_tokens"] += int(u.get("prompt_tokens") or 0)
        m["output_tokens"] += int(u.get("completion_tokens") or 0)
        m["reasoning_tokens"] += int((u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
        m["cost_usd"] = round(m["cost_usd"] + float(u.get("cost") or 0), 6)
    except Exception:
        pass


def stats() -> dict:
    """Counts only; never the key."""
    out = dict(_stats)
    out["usage_by_model"] = _usage
    out["enforcing"] = enforcing()
    out["uptime_minutes"] = round((time.time() - _stats["since"]) / 60, 1)
    return out
