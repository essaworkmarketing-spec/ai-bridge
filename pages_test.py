# Offline tests for reading in parts (pages.py, main.read_in_parts). No network.
# Run: python pages_test.py   (uses ../raw/none1.json and ../t22live/sheet.pdf when present)
import asyncio, json, os, sys, types

fails = 0
def check(ok, what):
    global fails
    fails += not ok
    print("PASS" if ok else "FAIL", what)

from pages import plan_parts, merge_parts, missing_hotels, split_pdf

check(plan_parts(13, 4) == [(1, 4), (5, 7), (8, 10), (11, 13)], "13 pages, 4 a part: four near-equal parts")
check(plan_parts(3, 4) == [(1, 3)], "short file stays one part")
check(plan_parts(8, 4) == [(1, 4), (5, 8)], "8 pages: two parts")

# A real reading cut into its pages and joined again must come back the same.
here = os.path.dirname(os.path.abspath(__file__))
real = os.path.join(here, "..", "raw", "none1.json")
if os.path.exists(real):
    whole = json.load(open(real, encoding="utf-8"))
    ranges = plan_parts(13, 4)
    parts = []
    for first, last in ranges:
        on = {h[0] for h in whole["hotel_stars"] if first <= h[2] <= last}
        p = {k: ([] if isinstance(v, list) else v) for k, v in whole.items()}
        p["hotel_stars"] = [[h[0], h[1], h[2] - first + 1] for h in whole["hotel_stars"] if h[0] in on]
        p["rate_rows"] = [r for r in whole["rate_rows"] if r[0] in on]
        p["sheet_notes"] = whole["sheet_notes"] if first == 1 else {"weekend": None, "view_basis": None}
        parts.append(p)
    joined = merge_parts(parts, [f for f, _ in ranges], [l - f + 1 for f, l in ranges])
    check(joined["rate_rows"] == whole["rate_rows"], "71 rows joined back in order")
    check(joined["hotel_stars"] == whole["hotel_stars"], "hotel pages made whole-file again")
    check(joined["sheet_notes"] == whole["sheet_notes"], "notes kept")
    check(missing_hotels(whole) == [], "real reading: no hotel without rows")
    cut = dict(whole, rate_rows=[r for r in whole["rate_rows"] if r[0] != "Azka Al Safa"])
    check(missing_hotels(cut) == ["Azka Al Safa"], "skipped hotel is noticed")

j = merge_parts([{"sheet_notes": {"weekend": None}, "other_charges": ["VAT 15%"], "x": None},
                 {"sheet_notes": {"weekend": "Thu-Fri"}, "other_charges": ["VAT 15%", "Kids 6-12: 50%"], "x": 5}],
                [1, 3], [2, 2])
check(j["sheet_notes"]["weekend"] == "Thu-Fri", "note from a later part fills a gap")
check(j["other_charges"] == ["VAT 15%", "Kids 6-12: 50%"], "same note on two parts counts once")
check(j["x"] == 5, "plain value: first that is set")
check(merge_parts([{"hotel_stars": [["A", 5, 7]]}], [5], [4])["hotel_stars"][0][2] == 7, "whole-file page number kept")

pdf = os.path.join(here, "..", "t22live", "sheet.pdf")
if os.path.exists(pdf):
    data = open(pdf, "rb").read()
    sp = split_pdf(data, 4)
    check(sp is not None and [(f, l) for f, l, _ in sp] == plan_parts(13, 4), "Rowa PDF splits into 4 parts")
    import pypdf, io
    check(sum(len(pypdf.PdfReader(io.BytesIO(b)).pages) for _, _, b in sp) == 13, "all 13 pages in the parts")
    check(split_pdf(data, 0) is None and split_pdf(data, 20) is None, "off / one part: file stays whole")
check(split_pdf(b"not a pdf", 4) is None, "broken PDF: file stays whole")

# main.read_in_parts with fake readers (fastapi/httpx stubbed when missing).
try:
    import fastapi, httpx  # noqa
except ImportError:
    fa = types.ModuleType("fastapi")
    class HTTPException(Exception):
        def __init__(self, status_code=500, detail=None): self.status_code, self.detail = status_code, detail
    class App:
        def __init__(self, *a, **k): pass
        def add_middleware(self, *a, **k): pass
        def get(self, *a, **k): return lambda f: f
        def post(self, *a, **k): return lambda f: f
    fa.FastAPI = App; fa.HTTPException = HTTPException
    fa.UploadFile = object; fa.Form = lambda **k: None; fa.Header = lambda **k: None
    sys.modules["fastapi"] = fa
    cm = types.ModuleType("fastapi.middleware.cors"); cm.CORSMiddleware = object
    sys.modules["fastapi.middleware"] = types.ModuleType("fastapi.middleware"); sys.modules["fastapi.middleware.cors"] = cm
    hx = types.ModuleType("httpx"); hx.TimeoutException = TimeoutError; hx.RequestError = OSError; hx.AsyncClient = object
    sys.modules["httpx"] = hx
import main

def part_no(payload):
    txt = payload["messages"][1]["content"][-1]["text"]
    return int(txt.split("holds pages ")[1].split(" ")[0])

async def run():
    if not os.path.exists(pdf):
        return
    data = open(pdf, "rb").read()
    base = {"model": "m", "messages": [{"role": "system", "content": "S"}, {"role": "user", "content": []}]}
    calls = []
    async def fake_voted(p, h, t, v):
        first = part_no(p); calls.append(first)
        if first == 5 and calls.count(5) == 1:  # first reading of pages 5-7 skips a hotel's rows
            return {"hotel_stars": [["B", 4, 1]], "rate_rows": []}
        return {"hotel_stars": [[f"H{first}", 5, 1], ["B", 4, 1]] if first == 5 else [[f"H{first}", 5, 1]],
                "rate_rows": [[f"H{first}", 5, "DBL", "1/1", "2/1", first]] + ([["B", 4, "DBL", "1/1", "2/1", 9]] if first == 5 else [])}
    main.read_voted = fake_voted
    r = await main.read_in_parts(base, {}, 1, 1, data, "s.pdf", "HINT", 4)
    check(r is not None and [x[0] for x in r["rate_rows"]] == ["H1", "H5", "B", "H8", "H11"], "parts read and joined in page order")
    check(calls.count(5) == 2 and len(calls) == 5, "only the part that skipped a hotel is read again")
    check([h[2] for h in r["hotel_stars"]] == [1, 5, 5, 8, 11], "page numbers of the whole file")
    check(base["messages"][1]["content"] == [], "the caller's payload is not changed")

    async def failing(p, h, t, v):
        if part_no(p) == 8:
            raise main.HTTPException(502, "x")
        return {"rate_rows": []}
    main.read_voted = failing
    check(await main.read_in_parts(base, {}, 1, 1, data, "s.pdf", "", 4) is None, "a failed part: read whole instead")
    check(await main.read_in_parts(base, {}, 1, 1, data, "s.pdf", "", 0) is None, "off by default")
    check(await main.read_in_parts(base, {}, 1, 1, b"x", "s.jpg", "", 4) is None, "images stay whole")

asyncio.run(run())
print("ALL PASS" if not fails else f"{fails} FAILED")
