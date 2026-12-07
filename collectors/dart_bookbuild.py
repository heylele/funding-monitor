"""공모 회사채 수요예측 결과 (DART 투자설명서 원문)
회차별: 참여 건수, 참여 금액, 단순 경쟁률(최초 발행예정금액 대비) → 최초 모집금액, 증액 배수, 미달 여부 계산
결과: data/raw/bond_book.json  {corp_code|회차: {...}}  (이미 처리한 회차는 건너뜀)
사용: python collectors/dart_bookbuild.py [시작일 YYYYMMDD]   (기본: 최근 60일)
"""
import datetime as dt, io, json, os, re, sys, time, zipfile, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
KEY = (os.environ.get("DART_API_KEY") or open(os.path.expanduser("~/.config/dart/key")).read()).strip()
# 기본: 2019년부터 아직 안 된 발행을 '최근 것부터' 처리하되 실행 시간 예산(BOOK_MAX_MIN, 기본 40분) 안에서만
# → 매일 자동 갱신 때 새 발행은 바로, 과거분은 며칠에 걸쳐 조금씩 채워짐
START = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else "20190101"
T0 = time.time()
BUDGET = float(os.environ.get("BOOK_MAX_MIN", "40")) * 60
SKIP = ("기업어음", "전환", "신주인수권", "교환")


def call(ep, **p):
    p["crtfc_key"] = KEY
    url = f"https://opendart.fss.or.kr/api/{ep}?" + urllib.parse.urlencode(p)
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read()
        except Exception:
            time.sleep(2 * (i + 1))
    return b""


def doc_text(rcept):
    try:
        z = zipfile.ZipFile(io.BytesIO(call("document.xml", rcept_no=rcept)))
    except Exception:
        return None
    parts = []
    for n in z.namelist():
        raw = z.read(n)
        try: parts.append(raw.decode("utf-8"))
        except UnicodeDecodeError: parts.append(raw.decode("cp949", "ignore"))
    s = "".join(parts).replace("&cr;", " ")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))


NUM = r"[\d,]+(?:\.\d+)?|-"


def nums(seg):
    out = []
    for x in re.findall(NUM, seg):
        try: out.append(float(x.replace(",", "")))
        except ValueError: out.append(None)
    return out


def parse_table(seg):
    """'건수 a b c ... 합계 수량 ... 경쟁률 x:1 ... y:1' → (합계 건수, 합계 수량, 합계 경쟁률)"""
    m = re.search(r"건수\s+(.*?)\s+수량\s+(.*?)\s+경쟁[률율]\s+(.*?)(?:주\s*1\)|\[회\s*차|$)", seg)
    if not m: return None
    cnt = [x for x in nums(m.group(1)) if x is not None]
    qty = [x for x in nums(m.group(2)) if x is not None]
    rat = re.findall(r"([\d.]+)\s*:\s*1", m.group(3))
    if not qty or not rat: return None
    return {"n": int(cnt[-1]) if cnt else None, "demand": qty[-1], "comp": float(rat[-1])}


def parse_doc(t):
    """회차별 수요예측 결과. 반환 {회차: {...}}"""
    res = {}
    i = t.find("수요예측 결과")
    # 실제 결과표는 '경쟁률 ... :1' 이 나오는 부분 — '[회차: 제X회]' 머리표가 있으면 회차별로 자름
    unit = 1e6 if re.search(r"단위\s*:\s*건\s*,\s*백만원", t) else 1e8
    for m in re.finditer(r"\[회\s*차\s*:\s*제?\s*([0-9][\w\-]*?)\s*회?\s*\]", t):
        seg = t[m.end(): m.end() + 1500]
        if not re.search(r"경쟁[률율]", seg[:1200]) or "건수" not in seg[:600]: continue
        r = parse_table(seg)
        um = re.search(r"단위\s*:\s*[^)]*?(억원|백만원|천원)", seg[:200])
        uu = {"억원": 1e8, "백만원": 1e6, "천원": 1e3}[um.group(1)] if um else unit
        if r and m.group(1) not in res: res[m.group(1)] = {**r, "unit": uu}
    if not res:  # 단일 회차 문서: 회차 머리표 없이 표 하나
        for m in re.finditer(r"단순경쟁[률율]|경쟁[률율]\s+[\d.]+\s*:\s*1", t):
            seg = t[max(0, m.start() - 900): m.start() + 600]
            r = parse_table(seg)
            if r: res["_single"] = {**r, "unit": unit}; break
    return res


def filings(corp, a, b):
    out, page = [], 1
    while True:
        try:
            d = json.loads(call("list.json", corp_code=corp, bgn_de=a, end_de=b, page_count=100, page_no=page))
        except Exception:
            break
        if d.get("status") != "000": break
        out += [x for x in d["list"] if x["report_nm"].strip().endswith("투자설명서") and "예비" not in x["report_nm"] and "일괄" not in x["report_nm"]]
        if page >= d["total_page"] or page >= 5: break
        page += 1
    return out


def work(item):
    corp, pay, tms = item
    if time.time() - T0 > BUDGET: return {}   # 시간 예산 초과 → 다음 실행에서 이어서
    p = dt.date.fromisoformat(pay)
    fs = filings(corp, (p - dt.timedelta(days=20)).strftime("%Y%m%d"), (p + dt.timedelta(days=3)).strftime("%Y%m%d"))
    for f in sorted(fs, key=lambda x: x["rcept_no"], reverse=True)[:2]:
        t = doc_text(f["rcept_no"])
        if not t or not re.search(r"경쟁[률율]", t): continue
        res = parse_doc(t)
        if not res: continue
        out = {}
        single = res.pop("_single", None)
        for tm in tms:
            r = res.get(tm) or (single if len(tms) == 1 and single else None)
            if r: out[f"{corp}|{tm}"] = {**r, "src": f["rcept_no"]}
        if out: return out
    return {f"{corp}|{tm}": {"none": True} for tm in tms}


if __name__ == "__main__":
    bonds = json.load(open(os.path.join(RAW, "bonds.json")))
    path = os.path.join(RAW, "bond_book.json")
    cache = json.load(open(path)) if os.path.exists(path) else {}
    since = f"{START[:4]}-{START[4:6]}-{START[6:]}"
    groups = {}
    for b in bonds:
        if (b.get("pay") or "") < since or any(x in (b.get("kind") or "") for x in SKIP): continue
        k = f"{b['corp_code']}|{b['tm']}"
        if k in cache and not os.environ.get("BOOK_REDO"): continue
        groups.setdefault((b["corp_code"], b["pay"]), []).append(b["tm"])
    items = sorted([(c, p, tms) for (c, p), tms in groups.items()], key=lambda x: x[1], reverse=True)  # 최근 발행부터
    print("[book] 대상 발행", len(items), flush=True)
    n = 0
    with ThreadPoolExecutor(int(os.environ.get("BOOK_THREADS", "8"))) as ex:
        futs = [ex.submit(work, it) for it in items]
        for f in as_completed(futs):
            try: cache.update(f.result())
            except Exception as e: print("[book] 오류", e)
            n += 1
            if n % 20 == 0:
                json.dump(cache, open(path, "w"), ensure_ascii=False); print("[book]", n, flush=True)
    json.dump(cache, open(path, "w"), ensure_ascii=False)
    ok = sum(1 for v in cache.values() if "comp" in v)
    left = sum(1 for (c, p), tms in groups.items() for tm in tms if f"{c}|{tm}" not in cache)
    print("[book] 완료", len(cache), "경쟁률 확보", ok, "남은 회차", left)
