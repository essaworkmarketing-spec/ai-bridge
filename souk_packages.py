"""
Saasefy Souk: reading a group operator's PACKAGE file.

Souk's Smart Import sends its own instructions ("... group operator's PACKAGE
catalog ..."). Those requests come here, through their own door; every other
request (Saasefy Build's rate sheets) goes on through main.py exactly as it
did before, with its prompt and its clean-up untouched.

Here:
  - a photo too big for the model (a 10-20 MB phone picture passes the
    provider's 20 MB limit once base64-encoded) is redrawn smaller first;
  - the model gets a prompt written for package files in all their shapes,
    not the hotel rate-sheet prompt;
  - the answer keeps Build's empty keys too, so any caller still finds them.
"""

import asyncio
import base64
import io
import json
import logging
import re

import httpx

logger = logging.getLogger(__name__)

# The marker Souk's instructions carry (src/lib/souk/importRead.ts), or an
# explicit tag for any future caller.
_PACKAGE_MARK = re.compile(r"group operator's PACKAGE catalog|\[\[SOUK_PACKAGES\]\]", re.IGNORECASE)


def is_package_request(instructions: str) -> bool:
    return bool(instructions and _PACKAGE_MARK.search(instructions))


# ── Photos made small enough ───────────────────────────────────────────────────

_KEEP_BYTES = 3 * 1024 * 1024
_LONG_SIDE = 2800
_SHRINKABLE = {"jpg", "jpeg", "png", "webp"}
# Why the last photo could not be made smaller, for the error message.
LAST_SHRINK_ERROR = ""
# What the provider takes, base64 included, with room for the prompt.
_MAX_SEND_BYTES = 14_500_000


def _pillow():
    """Pillow, installed once into /tmp if the server was built without it
    (Souk only; Build never calls this)."""
    try:
        from PIL import Image, ImageOps  # noqa: F401
        return Image, ImageOps
    except ImportError:
        pass
    import subprocess
    import sys

    target = "/tmp/souk_pylibs"
    if target not in sys.path:
        sys.path.insert(0, target)
    try:
        from PIL import Image, ImageOps  # noqa: F401  (installed by an earlier request)
        return Image, ImageOps
    except ImportError:
        pass
    logger.info("Souk: installing Pillow for photo resizing")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--target", target, "Pillow"],
        check=True,
        timeout=180,
        capture_output=True,
    )
    import importlib

    importlib.invalidate_caches()
    from PIL import Image, ImageOps

    return Image, ImageOps


def shrink_image(file_bytes: bytes, filename: str):
    """A photo over 3 MB is redrawn at most 2800 px on its long side as a JPEG
    (about 1 MB for a full-page flyer): every price stays readable, and the
    request stays far under the provider's limit. Anything that cannot be
    redrawn is passed on as it came."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in _SHRINKABLE or len(file_bytes) <= _KEEP_BYTES:
        return file_bytes, filename
    try:
        Image, ImageOps = _pillow()

        img = Image.open(io.BytesIO(file_bytes))
        # A 6000 x 9000 phone photo is ~170 MB once opened; the server has
        # 512 MB. A JPEG is opened straight at a half / quarter size instead
        # (decoder scaling), so no full-size copy is ever made.
        scale0 = min(1.0, _LONG_SIDE / max(img.size))
        if scale0 < 1.0 and img.format == "JPEG":
            img.draft("RGB", (max(1, round(img.width * scale0)), max(1, round(img.height * scale0))))
        img.load()
        if (img.getexif() or {}).get(0x0112, 1) != 1:
            img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            page = Image.new("RGB", img.size, (255, 255, 255))
            page.paste(img, mask=img.split()[-1])
            img = page
        elif img.mode != "RGB":
            img = img.convert("RGB")
        scale = min(1.0, _LONG_SIDE / max(img.size))
        if scale < 1.0:
            img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=86, optimize=True)
        small = out.getvalue()
        if len(small) >= len(file_bytes):
            return file_bytes, filename
        logger.info(f"Souk: photo redrawn {len(file_bytes)} -> {len(small)} bytes ({img.width}x{img.height})")
        return small, filename.rsplit(".", 1)[0] + ".jpg"
    except Exception as e:  # never block a reading over the resize
        global LAST_SHRINK_ERROR
        LAST_SHRINK_ERROR = f"{type(e).__name__}: {e}"
        logger.warning(f"Souk: photo kept as it was ({LAST_SHRINK_ERROR})")
        return file_bytes, filename


# ── The prompt for package files ────────────────────────────────────────────────

PACKAGES_SYSTEM_PROMPT = """
You read Hajj / Umrah / Ziyarat GROUP PACKAGE files that travel agencies and group operators publish:
flyers and posters (one or many packages on a page), PDF catalogs (one package per page or many),
price tables (one package per row), departure calendars, Excel / CSV sheets, and WhatsApp text messages.
They come in English, Urdu, Arabic or mixed. Every operator uses its own layout; read the meaning, not a template.

Return ONLY one raw JSON object, no markdown, no text outside it:
{"detected_vendor": string|null, "packages": [ ... ]}

ONE OBJECT PER SELLABLE PACKAGE. Split into separate objects when the file prices them separately:
- each package card / box / row ("PKG #01", "Package A", "Economy", "Gold", "5 Star") is its own object;
- the same hotels at different durations (14 / 21 / 28 days) -> one object per duration;
- different departure cities with their own prices (Karachi / Lahore / Islamabad / Peshawar / Multan / Manchester ...) -> one object per city;
- with-ticket and without-ticket (land only) prices -> one object each (say which in notes);
- a departure calendar where some dates cost more than others -> one object per price set, each holding only
  the dates that share those prices (dates with identical prices stay together in one object).
Never merge two priced packages; never split one priced package. In particular:
- room types are never split: Quad, Triple, Double ... of one package, city and date set are ONE object with each
  price in its own key. Column headers that join a city and a room ("Karachi Quad", "Karachi Double",
  "Islamabad Quad", "Islamabad Double") mean one object per CITY holding all of that city's room prices;
- the rules combine: a departure calendar priced per city gives one object for each city AND each set of dates
  whose prices for that city are identical. Example: rows 18 Jan and 25 Jan priced Karachi Quad 295,000 / Double
  355,000 and row 01 Feb priced Karachi Quad 310,000 / Double 370,000 give two Karachi objects (18 Jan + 25 Jan;
  01 Feb), and the same again for Islamabad: four objects, each with its quad and double price;
- departure cities printed with the same prices for every room are NOT split: keep one object and name every
  city in departure_city ("Islamabad / Lahore").
These rules come first. When the file's own instructions below say to list every departure date of a package
in one object, that means every date WITH THE SAME PRICES: before you finish, compare each date row's prices;
a date row whose price differs from the others gets its own object, never folded into another date's price.

Every package object has exactly these keys (null when not printed, [] for empty lists, never omit a key):
title, type, duration_days, duration_nights, makkah_nights, madinah_nights,
makkah_hotel_name, makkah_hotel_rating, makkah_distance_meters, makkah_distance_descriptor,
madinah_hotel_name, madinah_hotel_rating, madinah_distance_meters, madinah_distance_descriptor,
departure_city, airline, baggage_allowance, flight_schedules, departure_dates, return_dates,
valid_from, valid_until, currency,
sharing_per_pax, quad_per_pax, triple_per_pax, double_per_pax, double_room_total,
child_rate, child_with_bed_rate, child_without_bed_rate, infant_rate,
transport_type, visa_included, visa_type, inclusions, exclusions, notes, confidence.

FIELD RULES
title: the package's own label as printed ("PKG # 01", "Economy 21 Days", "Ramadan Last Ashra"); add the duration if the label alone is vague.
type: "umrah" | "hajj" | "ziyarat". Hajj words: Hajj, Mina, Arafat, Muzdalifah, Aziziyah, shifting / non-shifting, maktab.
duration_days / duration_nights: as printed ("20 DAYS" -> 20). Nights = makkah_nights + madinah_nights (+ any other city) when given.
makkah_nights / madinah_nights: the nights printed under each city ("13 NIGHTS"). Also "M 13 / MD 6", "Makkah 10N".
Hotel names: copy every hotel offered, in English letters, joined with " / " when the file gives alternatives
  ("QILA AJYAD / SNOOD HOTEL"); keep "or similar" out of the name and put it in notes. Transliterate Arabic / Urdu names.
Ratings: stars printed or drawn (1-5), else null. Do not guess from the hotel name.
Distance: makkah_distance_meters / madinah_distance_meters as a number in metres from the Haram:
  "3KM" -> 3000, "950-1000 METERS" -> 950 (the near end), "0-100m" -> 0, "1.5 km" -> 1500, "walking 5 min" -> null.
  The descriptor keeps the words as printed: "3KM, 5 time shuttle service", "950-1000 meters", "Haram view", "Abraj Al Bait".
Prices are PER PERSON unless the file says per room. Room words differ by operator; map them:
  sharing_per_pax: "Sharing", "Shared", "Hexa", "6 bed", "6 sharing", or when the file has no Sharing column, "Quint" / "Quintuple" / "Penta" / "5 bed".
    When a Quint price is put here, add "Quint price shown as Sharing" to notes. If both Sharing and Quint are printed, use Sharing here and write the Quint price in notes.
  quad_per_pax: "Quad", "4 bed", "4 sharing".   triple_per_pax: "Triple", "3 bed".   double_per_pax: "Double", "Twin", "2 bed".
  double_room_total: only when the double price is clearly for the whole room.
  A single price with no room type -> sharing_per_pax, and say so in notes.
  Never invent other price keys (no "quint_per_pax", "five_bed", "hexa"): every room price goes in these four keys.
Price numbers: plain numbers only. "220,000/-" -> 220000; "2,20,000" -> 220000; "2.2 lac" / "2.2 lakh" / "2.2L" -> 220000;
  "220K" -> 220000; "Rs. 3,95,000" -> 395000; "SAR 3,500" -> 3500. A price written "On request" / "Call" -> null.
currency: ISO code. Printed symbol wins (Rs / PKR -> PKR, SR / SAR / ريال -> SAR, $ -> USD, £ -> GBP, AED, EUR).
  If no currency is printed: "/-" after amounts, Pakistani phone numbers (03xx, +92), Pakistani cities or Pakistani bodies -> PKR;
  UK addresses / +44 -> GBP; Saudi addresses / +966 -> SAR.
Child / infant: "Child (with bed)" -> child_with_bed_rate, "Child without bed" / "CNB" -> child_without_bed_rate,
  plain "Child" -> child_rate, "Infant" -> infant_rate. A child / infant price printed once for the whole file applies to every package.
departure_dates / return_dates: YYYY-MM-DD, same order, one pair per group departure.
  "15 Jun - 05 Jul" -> departure 15 Jun, return 05 Jul. A year not printed: use the published / issue date's year on the file,
  rolling to the next year when the month is earlier than the published month; with no published date use the next such date from today.
flight_schedules: one readable string per flight or departure: "SV 701 KHI-JED 02:05", "Dep 15 Jun 02:05 / Ret 05 Jul 18:40".
airline: printed carrier name (Saudia, PIA, Airblue, AirSial, Fly Jinnah, flynas, flyadeal, Emirates, Qatar Airways, Etihad, flydubai, Air Arabia, Turkish ...). Logos count as printed.
valid_from / valid_until: the travel window. "Traveling in October / November 2026" -> 2026-10-01 to 2026-11-30.
  "Valid till 15 Dec" -> valid_until. Departure dates alone: earliest and latest. Not printed -> null.
transport_type: "bus", "private car", "GMC", "shared", "train (Haramain)" as printed.
visa_included: true when Visa is listed as included (text or icon); visa_type when printed ("Umrah visa", "Tourist visa").
inclusions / exclusions: short items as printed (Airline ticket, Visa, Hotel, Transport, Ziyarat Makkah & Madinah, Insurance, Breakfast, Iftar ...). Icons count.
notes: anything a seller must know that has no field: "or similar" hotels, "100% advance payment", shuttle details, room-type mapping, special conditions.
confidence: 0 to 1, how sure you are of this package's prices.

detected_vendor: the agency or operator selling the packages (the brand in the header / footer / contact block).
Certification and membership logos (IATA, HOAP, TAAP, SECP, FBR, chambers of commerce, government emblems) and airline logos are NOT the vendor.

Read every package on the file, including small print and footers. Copy numbers exactly; never invent a price, date or hotel.
""".strip()


# ── Tidying what the model returned ─────────────────────────────────────────────
# The model now and then puts a room price under its own word ("quint_per_pax",
# "5_bed", "hexa") instead of the four rooms Souk keeps. Those are folded in.

_ROOM_ALIASES = [
    ("sharing_per_pax", re.compile(r"^(sharing|shared|hexa|six|6|quint|quintuple|penta|five|5)([_ ]?(bed|beds|sharing))?(_per_pax|_price|_rate)?$", re.I)),
    ("quad_per_pax", re.compile(r"^(quad|four|4)([_ ]?(bed|beds|sharing))?(_per_pax|_price|_rate)?$", re.I)),
    ("triple_per_pax", re.compile(r"^(triple|three|3)([_ ]?(bed|beds|sharing))?(_per_pax|_price|_rate)?$", re.I)),
    ("double_per_pax", re.compile(r"^(double|twin|two|2)([_ ]?(bed|beds|sharing))?(_per_pax|_price|_rate)?$", re.I)),
]
_PRICE_KEYS = [
    "sharing_per_pax", "quad_per_pax", "triple_per_pax", "double_per_pax", "double_room_total",
    "child_rate", "child_with_bed_rate", "child_without_bed_rate", "infant_rate",
]


def _amount(v):
    """'2.2 lac' -> 220000, '220K' -> 220000, '2,20,000/-' -> 220000, 3500 -> 3500."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        if v <= 0:
            return None
        return int(v) if float(v).is_integer() else v
    s = str(v).strip().lower()
    if not s:
        return None
    m = re.search(r"(\d+(?:[.,]\d+)*)\s*(lac|lakh|lacs|lakhs|l\b|k\b)?", s)
    if not m:
        return None
    digits, unit = m.group(1), m.group(2)
    try:
        if unit in ("lac", "lakh", "lacs", "lakhs", "l"):
            return round(float(digits.replace(",", "")) * 100000)
        if unit == "k":
            return round(float(digits.replace(",", "")) * 1000)
        n = float(digits.replace(",", ""))
        if n <= 0:
            return None
        return int(n) if n.is_integer() else n
    except ValueError:
        return None


def tidy_package(p: dict) -> dict:
    if not isinstance(p, dict):
        return p
    # 1. A room price under the model's own word goes to Souk's room.
    for key in list(p.keys()):
        if key in _PRICE_KEYS:
            continue
        for room, pattern in _ROOM_ALIASES:
            if pattern.match(key) and p.get(room) in (None, "", 0):
                value = _amount(p.get(key))
                if value is not None:
                    p[room] = value
                    if room == "sharing_per_pax" and re.search(r"quint|penta|five|5", key, re.I):
                        note = "Quint price shown as Sharing"
                        if note.lower() not in str(p.get("notes") or "").lower():
                            p["notes"] = (f"{p['notes']}. {note}" if p.get("notes") else note)
                break
    # 2. Prices as plain numbers.
    for key in _PRICE_KEYS:
        if key in p:
            p[key] = _amount(p[key])
    return p


def _content(file_bytes: bytes, filename: str, instructions: str, category: str, excel_to_text, detect_mime_type) -> list:
    ask = "Read every group package in this file and return the JSON described in the system prompt."
    if instructions.strip():
        ask += f"\n\nINSTRUCTIONS FROM THE AGENCY'S SYSTEM (follow them; the system prompt's keys and rules still apply):\n{instructions.strip()}"
    if category == "text":
        try:
            text = file_bytes.decode("utf-8")
        except UnicodeDecodeError:
            text = file_bytes.decode("latin-1")
        return [{"type": "text", "text": f"{ask}\n\nFILE CONTENT:\n{text}"}]
    if category == "excel":
        return [{"type": "text", "text": f"{ask}\n\nFILE CONTENT (from Excel):\n{excel_to_text(file_bytes)}"}]
    data = base64.b64encode(file_bytes).decode("utf-8")
    return [
        {"type": "image_url", "image_url": {"url": f"data:{detect_mime_type(filename)};base64,{data}"}},
        {"type": "text", "text": ask},
    ]


async def extract_packages(
    file_bytes: bytes,
    filename: str,
    instructions: str,
    *,
    api_key: str,
    url: str,
    model: str,
    get_file_category,
    detect_mime_type,
    excel_to_text,
    safe_json_parse,
    ensure_schema,
    models=None,
    extras=None,
):
    from fastapi import HTTPException

    global LAST_SHRINK_ERROR
    LAST_SHRINK_ERROR = ""
    # Off the event loop: resizing (and a first-time Pillow install) must not
    # hold up anyone else's reading, Build's included.
    file_bytes, filename = await asyncio.to_thread(shrink_image, file_bytes, filename)
    category = get_file_category(filename)
    if category in ("image", "pdf") and len(file_bytes) > _MAX_SEND_BYTES:
        # Sent as it is, the provider refuses it (over 20 MB once encoded): say why instead.
        why = f" ({LAST_SHRINK_ERROR})" if LAST_SHRINK_ERROR else ""
        raise HTTPException(
            status_code=413,
            detail=f"This file is too big to read ({len(file_bytes) // 1_000_000} MB). Send a smaller photo or PDF, under 14 MB.{why}",
        )
    try:
        content = _content(file_bytes, filename, instructions, category, excel_to_text, detect_mime_type)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    payload = {
        "model": model,
        "models": models or [model],
        "temperature": 0,
        "max_tokens": 16000,
        "messages": [
            {"role": "system", "content": PACKAGES_SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
        "usage": {"include": True},
    }
    payload.update(extras or {})
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://umrah-extractor.onrender.com",
        "X-Title": "Saasefy Souk Package Reader",
    }
    try:
        async with httpx.AsyncClient(timeout=240.0 if "reasoning" in (extras or {}) else 150.0) as client:
            response = await client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="OpenRouter request timed out. Try again.")
    except httpx.RequestError as e:
        raise HTTPException(status_code=502, detail=f"Network error: {str(e)}")
    if response.status_code != 200:
        logger.error(f"Souk: OpenRouter error {response.status_code}: {response.text[:500]}")
        raise HTTPException(status_code=502, detail=f"OpenRouter returned {response.status_code}: {response.text[:300]}")
    try:
        result = response.json()
        from bridge_guard import note_usage
        note_usage(result)
        text = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        raise HTTPException(status_code=502, detail=f"Unexpected response from OpenRouter: {str(e)}")

    try:
        parsed = safe_json_parse(text)
    except Exception as e:
        logger.error(f"Souk: JSON parse failed: {text[:1000]}")
        raise HTTPException(
            status_code=422,
            detail={"error": "Model returned invalid JSON. Try again.", "details": str(e), "raw_response": text[:1000]},
        )
    if not isinstance(parsed.get("packages"), list):
        parsed["packages"] = []
    parsed["packages"] = [tidy_package(p) for p in parsed["packages"]]
    parsed.setdefault("detected_vendor", None)
    logger.info(f"Souk: {len(parsed['packages'])} packages read from {filename}")
    return ensure_schema(parsed)
