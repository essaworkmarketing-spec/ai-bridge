# Offline test of the half-price tier fallback in read_once (fake network).
import asyncio, sys, types, json
fa = types.ModuleType("fastapi")
class HTTPException(Exception):
    def __init__(self, status_code=500, detail=None): self.status_code, self.detail = status_code, detail
class App:
    def __init__(self, *a, **k): pass
    def add_middleware(self, *a, **k): pass
    def get(self, *a, **k): return lambda f: f
    def post(self, *a, **k): return lambda f: f
fa.FastAPI = App; fa.HTTPException = HTTPException; fa.UploadFile = object; fa.Form = lambda **k: None; fa.Header = lambda **k: None
sys.modules["fastapi"] = fa
cm = types.ModuleType("fastapi.middleware.cors"); cm.CORSMiddleware = object
sys.modules["fastapi.middleware"] = types.ModuleType("fastapi.middleware"); sys.modules["fastapi.middleware.cors"] = cm
hx = types.ModuleType("httpx")
class TO(Exception): pass
hx.TimeoutException = TO; hx.RequestError = OSError
sent = []
script = []
class Resp:
    def __init__(self, code, body): self.status_code, self._b = code, body; self.text = json.dumps(body)
    def json(self): return self._b
class Client:
    def __init__(self, timeout=None): self.timeout = timeout
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def post(self, url, headers=None, json=None):
        sent.append((dict(json), self.timeout))
        r = script.pop(0)
        if r == "timeout": raise TO()
        return r
hx.AsyncClient = Client
sys.modules["httpx"] = hx
import main
ok = lambda: Resp(200, {"choices": [{"message": {"content": '{"rate_rows": [1]}'}}]})
fails = 0
def check(c, w):
    global fails; fails += not c; print("PASS" if c else "FAIL", w)
async def run():
    script[:] = [ok()]; sent.clear()
    r = await main.read_once({"model": "m", "service_tier": "flex"}, {}, 120)
    check(r["rate_rows"] == [1] and sent[0][0].get("service_tier") == "flex" and sent[0][1] == 75, "flex answers: one call, short wait")
    script[:] = [Resp(429, {"error": "flex capacity"}), ok()]; sent.clear()
    r = await main.read_once({"model": "m", "service_tier": "flex"}, {}, 120)
    check(r["rate_rows"] == [1] and len(sent) == 2 and "service_tier" not in sent[1][0] and sent[1][1] == 120, "flex refused: normal tier reads it")
    script[:] = ["timeout", ok()]; sent.clear()
    r = await main.read_once({"model": "m", "service_tier": "flex"}, {}, 120)
    check(r["rate_rows"] == [1] and len(sent) == 2 and "service_tier" not in sent[1][0], "flex too slow: normal tier reads it")
    script[:] = [Resp(502, {"error": "x"})]; sent.clear()
    try:
        await main.read_once({"model": "m"}, {}, 120); check(False, "normal failure raises")
    except HTTPException as e:
        check(e.status_code == 502 and len(sent) == 1 and sent[0][1] == 120, "normal tier: failure raised as before, no retry")
    check(main.READ_TIER == "flex", "half-price tier on by default")
asyncio.run(run())
print("ALL PASS" if not fails else f"{fails} FAILED")
