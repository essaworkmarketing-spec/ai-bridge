"""
Three readings of the same sheet, one answer.

A model now and then misreads one cell (750 for 7,500), skips one value or
one row, and does it differently each time. Reading the sheet three times at
once and letting the readings vote removes those one-off slips:

  - the base is the most complete reading (the most hotels / rows);
  - each hotel, row or item of the base is matched with the same one in the
    other readings (by its name, room and dates, not by position);
  - a value of the base is replaced only when BOTH other readings agree on
    another value; with only two readings the base stands.

Nothing is ever dropped: every hotel and row of the base stays, so the vote
can only correct values, never lose data. Pure Python, no imports beyond the
standard library, so it is tested on its own (vote_test.py).
"""

import json
import re

_MISSING = object()

# Fields that say WHICH item it is (never voted on, used to match items).
_ID_FIELDS = ("name", "hotel", "hotel_name", "title", "route", "tour_name", "city", "period_from", "period_to", "room", "room_type")


def _norm(v):
    """A value as compared: numbers by value, text without case or extra spaces."""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        t = re.sub(r"\s+", " ", v).strip().lower()
        n = t.replace(",", "")
        if re.fullmatch(r"-?\d+(\.\d+)?", n):
            return float(n)
        return t
    if isinstance(v, (list, dict)):
        return json.dumps(v, sort_keys=True, default=str)
    return v


def _same(a, b):
    return _norm(a) == _norm(b)


def _words(s):
    return set(re.findall(r"[a-z0-9]+", str(s or "").lower()))


def _names_close(a, b):
    """Two spellings of one hotel name ("Rayhaan Al Marwa" / "Al Marwa Rayhaan Al Marwa")."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    if wa <= wb or wb <= wa:
        return True
    return len(wa & wb) / len(wa | wb) >= 0.5


def _row_id(item):
    """What identifies a list item: (name part, rest), or None when nothing does."""
    if isinstance(item, dict):
        name = next((item.get(k) for k in ("name", "hotel", "hotel_name", "title", "route", "tour_name") if item.get(k)), None)
        rest = tuple(_norm(item.get(k)) for k in ("city", "period_from", "period_to", "room", "room_type"))
        if name is None and all(r is None for r in rest):
            return None
        return (name, rest)
    if isinstance(item, list) and item and isinstance(item[0], str):
        # rate_rows: [hotel, stars, room, from, to, ...]; hotel_stars: [hotel, stars, page];
        # other_charges: [hotel, text].
        if len(item) >= 5:
            return (item[0], (_norm(item[2]), _norm(item[3]), _norm(item[4])))
        if len(item) == 2:
            return (item[0], (_norm(item[1]),))
        return (item[0], ())
    return None


def _match(item, others_list, used):
    """The same item in another reading's list, or _MISSING."""
    rid = _row_id(item)
    if rid is None:
        return _MISSING
    name, rest = rid
    exact = None
    close = None
    for i, other in enumerate(others_list):
        if i in used:
            continue
        oid = _row_id(other)
        if oid is None or oid[1] != rest:
            continue
        if _same(oid[0], name):
            exact = i
            break
        if close is None and _names_close(oid[0], name):
            close = i
    i = exact if exact is not None else close
    if i is None:
        return _MISSING
    used.add(i)
    return others_list[i]


def _vote_scalar(base, others):
    """The base value, unless both other readings agree on another one."""
    if len(others) < 2:
        return base
    a, b = others[0], others[1]
    if a is _MISSING or b is _MISSING:
        return base
    if _same(a, b) and not _same(a, base):
        return a
    return base


def _merge(base, others):
    others = [o for o in others if o is not _MISSING]
    if isinstance(base, dict):
        out = {}
        for k, v in base.items():
            if k in _ID_FIELDS:
                out[k] = v
                continue
            out[k] = _merge(v, [o.get(k, _MISSING) if isinstance(o, dict) else _MISSING for o in others])
        # A key the base lacks but both others carry alike (a value it skipped).
        if len(others) >= 2 and all(isinstance(o, dict) for o in others):
            for k, v in others[0].items():
                if k not in out and k in others[1] and _same(v, others[1][k]):
                    out[k] = v
        return out
    if isinstance(base, list):
        other_lists = [o if isinstance(o, list) else [] for o in others]
        identified = any(_row_id(x) is not None for x in base)
        if identified:
            used = [set() for _ in other_lists]
            return [_merge(item, [_match(item, ol, used[j]) for j, ol in enumerate(other_lists)]) for item in base]
        # Plain lists (a row's cells, a list of dates): voted cell by cell only
        # when every reading has the same length.
        if base and all(len(ol) == len(base) for ol in other_lists) and len(other_lists) >= 2:
            if isinstance(base[0], (dict, list)):
                return [_merge(x, [ol[i] for ol in other_lists]) for i, x in enumerate(base)]
            return [_vote_scalar(x, [ol[i] for ol in other_lists]) for i, x in enumerate(base)]
        return base
    return _vote_scalar(base, others)


def _size(reading):
    """How much a reading holds: the items in all its lists."""
    n = 0
    stack = [reading]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, list):
            n += len(v)
            stack.extend(x for x in v if isinstance(x, (dict, list)))
    return n


def merge_readings(readings):
    """One answer from up to three parsed readings (dicts). None when there are none."""
    readings = [r for r in readings if isinstance(r, dict)]
    if not readings:
        return None
    if len(readings) == 1:
        return readings[0]
    # The most complete reading is the base (a skipped row is likelier than an invented one).
    order = sorted(range(len(readings)), key=lambda i: -_size(readings[i]))
    base = readings[order[0]]
    others = [readings[i] for i in order[1:]]
    return _merge(base, others)


def same_reading(a, b):
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
