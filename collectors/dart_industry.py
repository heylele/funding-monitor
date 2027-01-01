"""기업 업종(표준산업분류 코드) — DART 기업개황(company.json). 한 번 받은 기업은 다시 받지 않는다.
대상: 최근 13개월 메자닌·공모채·사모채 발행사 + 앞으로 13개월 안 만기·풋 도래 기업
출력: data/raw/industry.json  {corp_code: 산업분류코드}
"""
import datetime as dt, json, os, sys, time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "collectors"))
import duelib  # noqa: E402
from dart_health import call, KEY  # noqa: E402

RAW = os.path.join(ROOT, "data", "raw")
PATH = os.path.join(RAW, "industry.json")

if __name__ == "__main__":
    if not KEY: print("[industry] DART_API_KEY 없음 → 건너뜀"); sys.exit(0)
    have = json.load(open(PATH, encoding="utf-8")) if os.path.exists(PATH) else {}
    _cc = duelib.load("corp_codes.json", {}) or {}
    by_name = duelib.Names(_cc.get("by_name", {}), _cc.get("by_code", {}))
    since = duelib.add_months(dt.date.today(), -13).isoformat()
    want = {m["corp_code"] for m in duelib.load("mezz.json", []) if (m.get("pay") or m.get("board") or "") >= since}
    want |= {b["corp_code"] for b in duelib.load("bonds.json", []) if (b.get("pay") or "") >= since}
    for o in duelib.obligations(dt.date.today(), 13)[0]:
        if "PCBO" in (o.get("tm") or ""): continue
        want.add(o["corp_code"] or by_name.get(duelib.norm(o["corp"])))
    for r in (duelib.load("ksd_bonds.json", {}) or {}).values():
        if r.get("kind") == "일반회사채" and (r.get("iss") or "") >= since.replace("-", "") and "PCBO" not in (r.get("nm") or ""):
            want.add(by_name.get(duelib.norm(r.get("isur"))))
    todo = sorted(c for c in want if c and c not in have)[: int(os.environ.get("IND_MAX", "3000"))]
    print("[industry] 대상", len(want), "새로 수집", len(todo), flush=True)

    def one(c):
        d = call("company.json", corp_code=c)
        return c, d.get("induty_code") if d.get("status") == "000" else None

    t0 = time.time()
    with ThreadPoolExecutor(6) as ex:
        for i, (c, v) in enumerate(ex.map(one, todo), 1):
            if v: have[c] = v
            if i % 200 == 0:
                json.dump(have, open(PATH, "w")); print(f"  {i}/{len(todo)} {time.time()-t0:.0f}s", flush=True)
    json.dump(have, open(PATH, "w"))
    print("[industry] 저장", len(have))
