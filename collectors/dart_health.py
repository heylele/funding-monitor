"""만기·풋 도래 기업의 유동성 점검용 재무·공시 수집 (OpenDART)

대상: duelib.obligations() 가 돌려주는 이달~2개월 뒤 말일 사이 회사채·CB/BW/EB 만기·풋 도래 기업
수집:
  1) 최근 분기·반기·연간 재무제표 전체(fnlttSinglAcntAll) — 연결 우선, 없으면 별도
     현금성자산·단기금융상품·유동자산·유동부채·단기차입금·유동성 장기부채/사채·부채·자본·자본금·매출·영업이익·순이익
  2) 최근 12개월 공시 목록(list.json)에서 부실 신호(회생·부도·기한이익상실·원리금 미지급·감사의견·관리종목 등)
캐시: data/raw/health.json (기업별 7일), data/raw/corp_codes.json (DART 고유번호, 30일)
사용: python collectors/dart_health.py [--months 3] [--max 900]
"""
import argparse, datetime as dt, io, json, os, re, sys, time, zipfile
import urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import duelib  # noqa: E402

RAW = os.path.join(ROOT, "data", "raw")
BASE = "https://opendart.fss.or.kr/api/"
KEY = (os.environ.get("DART_API_KEY") or (open(os.path.expanduser("~/.config/dart/key")).read() if os.path.exists(os.path.expanduser("~/.config/dart/key")) else "")).strip()
TODAY = dt.date.today()
CALLS = [0]


def call(ep, **p):
    p["crtfc_key"] = KEY
    url = BASE + ep + "?" + urllib.parse.urlencode(p)
    for i in range(4):
        try:
            CALLS[0] += 1
            with urllib.request.urlopen(url, timeout=40) as r:
                raw = r.read()
            if ep.endswith(".xml"): return raw
            d = json.loads(raw.decode("utf-8"))
            if d.get("status") == "020": time.sleep(8); continue
            return d
        except Exception:
            time.sleep(2 * (i + 1))
    return {"status": "err"}


def corp_codes():
    p = os.path.join(RAW, "corp_codes.json")
    if os.path.exists(p):
        c = json.load(open(p, encoding="utf-8"))
        if c.get("asof", "") >= (TODAY - dt.timedelta(days=30)).isoformat(): return c
    raw = call("corpCode.xml")
    if not isinstance(raw, bytes): return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {"by_name": {}, "by_code": {}}
    z = zipfile.ZipFile(io.BytesIO(raw))
    root = ET.fromstring(z.read(z.namelist()[0]))
    by_name, by_code = {}, {}
    for el in root.iter("list"):
        code = el.findtext("corp_code"); nm = el.findtext("corp_name") or ""; sc = (el.findtext("stock_code") or "").strip()
        by_code[code] = [nm, sc]
        k = duelib.norm(nm)
        # 같은 이름이 여럿이면 상장사 우선
        if k not in by_name or (sc and not by_code[by_name[k]][1]): by_name[k] = code
    c = {"asof": TODAY.isoformat(), "by_name": by_name, "by_code": by_code}
    json.dump(c, open(p, "w", encoding="utf-8"), ensure_ascii=False)
    return c


# 계정 매핑: (키, account_id 후보, account_nm 정규식)
ACC = [
    ("cash", ("ifrs-full_CashAndCashEquivalents",), r"^현금및현금성자산$"),
    ("stfin", ("ifrs-full_ShorttermDepositsNotClassifiedAsCashEquivalents", "dart_ShortTermDepositsNotClassifiedAsCashEquivalents"), r"^단기금융(상품|자산)$"),
    ("ca", ("ifrs-full_CurrentAssets",), r"^유동자산$"),
    ("cl", ("ifrs-full_CurrentLiabilities",), r"^유동부채$"),
    ("liab", ("ifrs-full_Liabilities",), r"^부채총계$"),
    ("eq", ("ifrs-full_Equity",), r"^자본총계$"),
    ("cap", ("ifrs-full_IssuedCapital",), r"^자본금$"),
    ("rev", ("ifrs-full_Revenue",), r"^(매출액|영업수익|수익\(매출액\))$"),
    ("op", ("dart_OperatingIncomeLoss",), r"^영업(이익|손실|이익\(손실\))$"),
    ("ni", ("ifrs-full_ProfitLoss",), r"^(당기순이익|분기순이익|반기순이익|당기순이익\(손실\)|분기순이익\(손실\)|반기순이익\(손실\))$"),
]
STDEBT = re.compile(r"^(단기차입금|유동성장기(차입금|부채)|유동성사채|유동성전환사채|유동성신주인수권부사채|유동성교환사채|단기사채|전환사채|신주인수권부사채|교환사채|유동성리스부채)$")


def amt(s):
    try: return float(str(s).replace(",", ""))
    except Exception: return None


def periods():
    y = TODAY.year
    # 공시 시점 고려: 3분기(11014)는 11월 중순, 반기(11012)는 8월 중순, 사업(11011)은 3월 말
    cand = [(y, "11014"), (y, "11012"), (y - 1, "11011")]
    return cand


RNM = {"11011": "사업", "11012": "반기", "11013": "1분기", "11014": "3분기"}


def fin(code):
    for y, rc in periods():
        for fs in ("CFS", "OFS"):
            d = call("fnlttSinglAcntAll.json", corp_code=code, bsns_year=str(y), reprt_code=rc, fs_div=fs)
            if d.get("status") != "000" or not d.get("list"): continue
            f = {"period": f"{y} {RNM[rc]}", "basis": "연결" if fs == "CFS" else "별도"}
            std = 0.0; seen = set()
            for row in d["list"]:
                aid, anm, sj = row.get("account_id") or "", (row.get("account_nm") or "").replace(" ", ""), row.get("sj_div")
                v = amt(row.get("thstrm_add_amount")) if sj in ("IS", "CIS") and row.get("thstrm_add_amount") not in (None, "") else amt(row.get("thstrm_amount"))
                if v is None: continue
                for k, ids, rx in ACC:
                    if k in f: continue
                    if k in ("rev", "op", "ni") and sj not in ("IS", "CIS"): continue
                    if k not in ("rev", "op", "ni") and sj != "BS": continue
                    if aid in ids or re.match(rx, anm): f[k] = v
                if sj == "BS" and STDEBT.match(anm) and anm not in seen:
                    seen.add(anm); std += v
            f["stdebt"] = std or None
            if "ca" in f or "cash" in f: return f
        # 이 기간에 아무것도 없으면 이전 기간
    return None


RED = re.compile(r"회생절차|파산|부도발생|기한의?이익(의)?상실|원리금.*미지급|채무불이행|영업정지|해산사유|감사의견.*(거절|부적정|한정)|의견거절|상장폐지|관리종목|워크아웃|채권금융기관.*관리|자본잠식")
AMB = re.compile(r"매매거래정지(?!해제)|불성실공시|횡령|배임|감사보고서.*제출.*지연|투자주의환기|계속기업|최대주주.*변경|소송.*제기")


def events(code):
    bgn = (TODAY - dt.timedelta(days=365)).strftime("%Y%m%d")
    out, page = [], 1
    while page <= 5:
        d = call("list.json", corp_code=code, bgn_de=bgn, end_de=TODAY.strftime("%Y%m%d"), page_count=100, page_no=page)
        if d.get("status") != "000": break
        for x in d.get("list", []):
            nm = re.sub(r"\s", "", x.get("report_nm") or "")
            lvl = "red" if RED.search(nm) else "amber" if AMB.search(nm) else None
            if lvl == "red" and re.search(r"해제|해소|철회|취하|기각|취소", nm): lvl = "amber"
            if lvl: out.append({"d": f"{x['rcept_dt'][:4]}-{x['rcept_dt'][4:6]}-{x['rcept_dt'][6:]}", "nm": x["report_nm"].strip(), "rcept": x["rcept_no"], "lvl": lvl})
        if page >= int(d.get("total_page") or 1): break
        page += 1
    return out[:12]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--months", type=int, default=3); ap.add_argument("--max", type=int, default=900)
    a = ap.parse_args()
    if not KEY: print("[health] DART_API_KEY 없음 → 건너뜀"); sys.exit(0)
    cc = corp_codes()
    obs, S, E = duelib.obligations(TODAY, a.months)
    # 예탁원 발행사명 → DART 고유번호
    codes = {}
    for o in obs:
        if o["fin"]: continue   # 금융사(카드·캐피탈·증권 등)는 유동비율 지표가 맞지 않아 제외, 등급으로만 본다
        c = o["corp_code"] or cc["by_name"].get(duelib.norm(o["corp"]))
        if c: codes[c] = codes.get(c, 0) + o["amt"]
    path = os.path.join(RAW, "health.json")
    h = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    stale = (TODAY - dt.timedelta(days=7)).isoformat()
    todo = [c for c, _ in sorted(codes.items(), key=lambda kv: -kv[1]) if h.get(c, {}).get("asof", "") < stale][: a.max]
    print(f"[health] 기간 {S}~{E} 도래 {len(obs)}건, 기업 {len(codes)}곳, 새로 수집 {len(todo)}곳")

    def one(c):
        try: return c, {"asof": TODAY.isoformat(), "fin": fin(c), "ev": events(c)}
        except Exception as e: return c, None

    t0 = time.time()
    with ThreadPoolExecutor(6) as ex:
        for i, (c, v) in enumerate(ex.map(one, todo), 1):
            if v: h[c] = v
            if i % 50 == 0:
                json.dump(h, open(path, "w", encoding="utf-8"), ensure_ascii=False)
                print(f"  {i}/{len(todo)} · 호출 {CALLS[0]} · {time.time()-t0:.0f}s")
    # 오래된(대상에서 빠진 지 90일 넘은) 캐시 정리
    old = (TODAY - dt.timedelta(days=90)).isoformat()
    h = {k: v for k, v in h.items() if k in codes or v.get("asof", "") >= old}
    json.dump(h, open(path, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"[health] 저장 {len(h)}곳 · API 호출 {CALLS[0]}회 · {time.time()-t0:.0f}s")
