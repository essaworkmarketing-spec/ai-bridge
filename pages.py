"""
Reading a long PDF in parts: an option, off unless asked for.

A long sheet read in one go asks the model for one very long answer (Rowa:
13 pages, 71 rows x 15 columns), and a long answer is where a model now and
then skips a value, a row or a hotel. Read in parts of a few pages, each
answer is short, and the parts are read at the same time, so it is no slower.
Every page is still read ONCE: the answer (the costly part) is as long as
before; only the instructions repeat per part, which are the cheap part.

  split_pdf(bytes, per_part)  -> [(first page, last page, part PDF), ...] or None
  merge_parts(readings, firsts, sizes)
                              -> one answer: lists joined in page order,
                                 notes from the first part that has them,
                                 page numbers in hotel_stars made whole-file.
  missing_hotels(reading)     -> hotels listed in hotel_stars with no rows
                                 (a sign the reading skipped something).

Pure Python plus pypdf (installed once into /tmp when the server lacks it,
as souk_packages.py does for Pillow).
"""

import io
import json
import logging
import re

logger = logging.getLogger(__name__)


def _pypdf():
    try:
        import pypdf  # noqa: F401
        return pypdf
    except ImportError:
        pass
    import importlib
    import subprocess
    import sys

    target = "/tmp/bridge_pylibs"
    if target not in sys.path:
        sys.path.insert(0, target)
    try:
        import pypdf  # noqa: F401
        return pypdf
    except ImportError:
        pass
    logger.info("Installing pypdf for reading in parts")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--target", target, "pypdf"],
        check=True,
        timeout=180,
        capture_output=True,
    )
    importlib.invalidate_caches()
    import pypdf

    return pypdf


def plan_parts(n_pages: int, per_part: int):
    """Page ranges [(first, last), ...] of near-equal size, at most per_part pages each."""
    if per_part < 1 or n_pages <= per_part:
        return [(1, n_pages)]
    n_parts = -(-n_pages // per_part)
    base, extra = divmod(n_pages, n_parts)
    out, start = [], 1
    for i in range(n_parts):
        size = base + (1 if i < extra else 0)
        out.append((start, start + size - 1))
        start += size
    return out


def split_pdf(data: bytes, per_part: int, max_pages: int = 60):
    """[(first page, last page, part bytes), ...], or None when the file stays whole
    (one part only, too many pages, or a PDF that cannot be split)."""
    try:
        pypdf = _pypdf()
        reader = pypdf.PdfReader(io.BytesIO(data))
        n = len(reader.pages)
        if n > max_pages:
            return None
        ranges = plan_parts(n, per_part)
        if len(ranges) < 2:
            return None
        out = []
        for first, last in ranges:
            w = pypdf.PdfWriter()
            for i in range(first - 1, last):
                w.add_page(reader.pages[i])
            buf = io.BytesIO()
            w.write(buf)
            out.append((first, last, buf.getvalue()))
        return out
    except Exception as e:  # damaged or locked PDF: it is read whole, as before
        logger.warning(f"Reading in parts skipped: {e}")
        return None


def _empty(v):
    return v is None or v == "" or v == [] or v == {}


def _page_in_file(local, first, size):
    """A page number the model gave inside its part, as a page of the whole file.
    It is told to count from 1; a number that only fits the whole file is kept."""
    try:
        p = int(local)
    except (TypeError, ValueError):
        return first
    if 1 <= p <= size:
        return first + p - 1
    if first <= p <= first + size - 1:
        return p
    return first


def merge_parts(readings, firsts, sizes):
    """One answer from the readings of each part, in page order."""
    readings = [r if isinstance(r, dict) else {} for r in readings]
    keys = []
    for r in readings:
        for k in r:
            if k not in keys:
                keys.append(k)
    out = {}
    for k in keys:
        vals = [r.get(k) for r in readings]
        present = [v for v in vals if v is not None]
        if present and all(isinstance(v, list) for v in present):
            joined, seen = [], set()
            for v, first, size in zip(vals, firsts, sizes):
                if not isinstance(v, list):
                    continue
                for item in v:
                    if k == "hotel_stars":
                        if isinstance(item, list) and len(item) >= 3:
                            item = list(item)
                            item[2] = _page_in_file(item[2], first, size)
                        elif isinstance(item, dict) and "page" in item:
                            item = dict(item)
                            item["page"] = _page_in_file(item["page"], first, size)
                    # The same note or line read on two parts counts once.
                    sig = json.dumps(item, sort_keys=True, default=str)
                    if sig in seen and not isinstance(item, (list, dict)):
                        continue
                    seen.add(sig)
                    joined.append(item)
            out[k] = joined
        elif present and all(isinstance(v, dict) for v in present):
            sub = {}
            for d in present:
                for sk, sv in d.items():
                    if sk not in sub or _empty(sub[sk]):
                        sub[sk] = sv
            out[k] = sub
        else:
            out[k] = next((v for v in present if not _empty(v)), present[0] if present else None)
    return out


def _key(name):
    return " ".join(re.findall(r"[a-z0-9]+", str(name or "").lower()))


def missing_hotels(reading):
    """Hotels the reading lists (hotel_stars) but gives no rate rows for."""
    if not isinstance(reading, dict):
        return []
    listed = reading.get("hotel_stars")
    rows = reading.get("rate_rows")
    if not isinstance(listed, list) or not listed or not isinstance(rows, list):
        return []
    have = {_key(r[0]) for r in rows if isinstance(r, list) and r}
    have |= {_key(r.get("hotel") or r.get("name")) for r in rows if isinstance(r, dict)}
    out = []
    for e in listed:
        name = e[0] if isinstance(e, list) and e else (e.get("name") or e.get("hotel")) if isinstance(e, dict) else None
        if name and _key(name) not in have:
            out.append(name)
    return out
