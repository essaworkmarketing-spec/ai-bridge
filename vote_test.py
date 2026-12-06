"""Checks for vote.py:  python vote_test.py"""
from vote import merge_readings

fails = 0
def check(ok, what):
    global fails
    if not ok:
        fails += 1
    print("PASS" if ok else "FAIL", what)

row = lambda bed, sah=150, name="Zamzam Pullman Makkah": [name, 5, "DBL City View", "27/2/2027", "9/3/2027", 42000, None, True, bed, None, 7000, None, "INC", sah, "Makkah"]

# One reading misreads a cell: the two others win.
m = merge_readings([{"rate_rows": [row(650)]}, {"rate_rows": [row(6500)]}, {"rate_rows": [row(6500)]}])
check(m["rate_rows"][0][8] == 6500, "750-style slip outvoted")

# One reading skips a value: the two others fill it.
m = merge_readings([{"rate_rows": [row(6500, None)]}, {"rate_rows": [row(6500, 150)]}, {"rate_rows": [row(6500, 150)]}])
check(m["rate_rows"][0][13] == 150, "skipped sahour filled")

# Rows found by name, room and dates, not position; another spelling of the name still matches.
a = {"rate_rows": [row(6500), row(7500, 150, "Rayhaan Al Marwa")]}
b = {"rate_rows": [row(750, 150, "Al Marwa Rayhaan Al Marwa"), row(6500)]}
c = {"rate_rows": [row(7500, 150, "Al Marwa Rayhaan"), row(6500)]}
m = merge_readings([b, a, c])
beds = {r[0]: r[8] for r in m["rate_rows"]}
check(sorted(beds.values()) == [6500, 7500], f"rows matched across order and spelling {beds}")

# A row only one reading has is kept (never lose data); the most complete reading is the base.
m = merge_readings([{"rate_rows": [row(6500)]}, {"rate_rows": [row(6500), row(7500, 150, "Movenpick Hotel Makkah")]}, {"rate_rows": [row(6500)]}])
check(len(m["rate_rows"]) == 2, "row seen once kept")

# Two readings, disagreeing: the base stands.
m = merge_readings([{"hotels": [{"name": "A", "city": "Makkah", "quad": 100}]}, {"hotels": [{"name": "A", "city": "Makkah", "quad": 120}]}])
check(m["hotels"][0]["quad"] in (100, 120), "two readings: no vote, base kept")

# Hotels: a null price filled when both others agree; text numbers compare as numbers.
h = lambda q, t=None: {"name": "ARAFAT ZAHBI", "city": "Makkah", "quad": q, "triple": t, "confidence": "high"}
m = merge_readings([{"hotels": [h(None, 200)]}, {"hotels": [h(230, "200")]}, {"hotels": [h("230", 200)]}])
check(m["hotels"][0]["quad"] in (230, "230") and m["hotels"][0]["triple"] in (200, "200"), "hotel price filled, numbers as numbers")

# Same period hotels kept apart by their dates.
p = lambda f, t, q: {"name": "X", "city": "Makkah", "period_from": f, "period_to": t, "quad": q}
m = merge_readings([{"hotels": [p("06 FEB", "27 FEB", 10), p("27 FEB", "11 MAR", 20)]}, {"hotels": [p("27 FEB", "11 MAR", 20), p("06 FEB", "27 FEB", 10)]}, {"hotels": [p("06 FEB", "27 FEB", 10), p("27 FEB", "11 MAR", 21)]}])
check([x["quad"] for x in m["hotels"]] == [10, 20], "periods matched by dates")

# Real readings of the Rowa sheet (one with 650 / 750 package beds).
import json, os, sys
raw = sys.argv[1] if len(sys.argv) > 1 else None
if raw:
    rs = [json.load(open(os.path.join(raw, f"none{i}.json"), encoding="utf8")) for i in (1, 2, 3)]
    m = merge_readings(rs)
    bad = [r for r in m["rate_rows"] if r[7] is True and isinstance(r[8], (int, float)) and r[8] < 1000 and r[8] not in (0,)]
    check(not bad, f"real Rowa readings: no package bed under 1000 ({[(r[0], r[8]) for r in bad]})")
    check(len(m["rate_rows"]) == max(len(r["rate_rows"]) for r in rs), "real Rowa readings: every row kept")
    az = [r[13] for r in m["rate_rows"] if "Azka" in r[0] and r[7] is False]
    check(az and all(x == 150 for x in az), f"real Rowa readings: Azka Al Safa sahour 150 though one reading skipped it ({az})")

print("ALL PASS" if not fails else f"{fails} FAILED")
