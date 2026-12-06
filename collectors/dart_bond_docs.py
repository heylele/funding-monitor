"""공모 회사채 원문 파싱: 확정 발행금리, 민평 대비 가산금리, 신용등급, 수요예측(기관 청약 건수)
- 증권발행실적보고서 → 회차별 신용등급·상환기일·기관 배정 건수
- 같은 발행의 마지막 [발행조건확정]증권신고서 → 회차별 확정 이자율, 개별민평 대비 가산(bp)
결과: data/raw/bond_docs.json  {corp_code|회차: {...}}  (증분: 이미 처리한 접수번호는 건너뜀)
사용: python collectors/dart_bond_docs.py [시작일 YYYYMMDD]
"""
import datetime as dt, io, json, os, re, sys, time, zipfile, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
KEY = (os.environ.get("DART_API_KEY") or open(os.path.expanduser("~/.config/dart/key")).read()).strip()
START = sys.argv[1] if len(sys.argv) > 1 else (dt.date.today() - dt.timedelta(days=60)).strftime("%Y%m%d")
END = dt.date.today().strftime("%Y%m%d")


def call(ep, **p):
    p["crtfc_key"] = KEY
    url = f"https://opendart.fss.or.kr/api/{ep}?" + urllib.parse.urlencode(p)
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=40) as r:
                return r.read()
        except Exception:
            time.sleep(2 * (i + 1))
    return b""


def doc_text(rcept):
    b = call("document.xml", rcept_no=rcept)
    try:
        z = zipfile.ZipFile(io.BytesIO(b))
        parts = []
        for n in z.namelist():
            raw = z.read(n)
            try: parts.append(raw.decode("utf-8"))
            except UnicodeDecodeError: parts.append(raw.decode("cp949", "ignore"))  # 2021년 이전 문서는 EUC-KR
        s = "".join(parts)
    except Exception:
        return None
    s = s.replace("&cr;", " ").replace("&amp;", "&")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))


PAYS = {}  # corp → 납입일 목록 (bonds.json)


def windows(dates):
    """납입일 주변(-30일~+5일) 창을 겹치면 합쳐서 반환 — 증권사처럼 파생결합증권 공시가 많은 곳도 가볍게 조회"""
    ws = []
    for d in sorted(dates):
        a, b = d - dt.timedelta(days=30), d + dt.timedelta(days=5)
        if ws and a <= ws[-1][1]: ws[-1][1] = max(ws[-1][1], b)
        else: ws.append([a, b])
    return ws


def filings(corp):
    out = []
    for a, b in windows(PAYS.get(corp, [])):
        page = 1
        while True:
            try:
                d = json.loads(call("list.json", corp_code=corp, bgn_de=a.strftime("%Y%m%d"), end_de=b.strftime("%Y%m%d"), pblntf_ty="C", page_count=100, page_no=page))
            except Exception:
                break
            if d.get("status") != "000": break
            out += [x for x in d["list"] if "실적보고서" in x["report_nm"] or "발행조건확정" in x["report_nm"]]
            if page >= d["total_page"] or page >= 10: break
            page += 1
    return list({x["rcept_no"]: x for x in out}.values())


GRADE = re.compile(r"\b(AAA|AA[+0\-]?|A[+0\-]?|BBB[+0\-]?|BB[+0\-]?|B[+0\-]?|CCC|A[123][+0\-]?)(?=\s|$)")


def parse_result(t):
    """실적보고서: 회차별 등급·기관 배정 건수"""
    res = {}
    blocks = re.split(r"회차\s*:\s*", t)
    for blk in blocks[1:]:
        tm = blk.split(" ")[0].strip()
        if "신용평가등급" in blk[:600]:
            seg = blk[blk.find("신용평가등급"):blk.find("신용평가등급") + 200]
            g = GRADE.findall(seg)
            if g: res.setdefault(tm, {})["grades"] = g[:3]
        m = re.search(r"기관투자자\s*-\s*-\s*(\d+)\s", blk)
        if m: res.setdefault(tm, {})["inst_n"] = int(m.group(1))
    return res


def parse_pricing(t):
    """발행조건확정: 회차별 확정 이자율(마지막 값), 개별민평 대비 가산 %p"""
    res = {}
    TR = r"\[(?:제\s*)?(?:회차\s*:\s*)?([0-9][\w\-]*?)\s*회?\]"
    for m in re.finditer(TR + r"\s*(?:이자율|연리이자율\(%\))\s*:\s*([\d.]+)\s*%?", t):
        res.setdefault(m.group(1), {})["rate"] = float(m.group(2))
    for m in re.finditer(TR + r".{0,400}?개별민평[^%]{0,160}?([+\-]?\s?\d+\.\d+)\s*%p", t):
        res.setdefault(m.group(1), {}).setdefault("vs_mp", round(float(m.group(2).replace(" ", "")) * 100))
    m = re.search(r"이자율은[^.]{0,120}?연\s*([\d.]+)\s*%\s*로\s*한다", t) or re.search(r"산정된\s*발행금리\s*\(?\s*([\d.]+)\s*%", t) \
        or re.search(r"(?:확정\s*)?(?:표면)?이자율\s*:\s*연\s*([\d.]+)\s*%", t)
    if m:
        try: res["_single"] = {"rate": float(m.group(1))}
        except ValueError: pass
    return res


def work(corp):
    fs = filings(corp)
    res = [x for x in fs if "증권발행실적보고서" in x["report_nm"]]
    # 실적보고서는 파생결합증권 것도 많음 → 회사채 납입일 ±3일 이내 것만
    pays = PAYS.get(corp, set())
    res = [x for x in res if any(abs((dt.datetime.strptime(x["rcept_dt"], "%Y%m%d").date() - p).days) <= 3 for p in pays)]
    prc = sorted([x for x in fs if "발행조건확정" in x["report_nm"] and "채무" in x["report_nm"]], key=lambda x: x["rcept_no"])
    out = {}
    for r in res:
        t = doc_text(r["rcept_no"])
        if not t or "회차별 발행총액" not in t and "신용평가" not in t: continue
        info = parse_result(t)
        if not info: continue
        rd = dt.datetime.strptime(r["rcept_dt"], "%Y%m%d").date()
        cand = [p for p in prc if 0 <= (rd - dt.datetime.strptime(p["rcept_dt"], "%Y%m%d").date()).days <= 25]
        pr = {}
        for p in cand[::-1][:2]:  # 마지막(금리 확정) 우선, 없으면 그 전 것
            tp = doc_text(p["rcept_no"])
            if tp:
                for k, v in parse_pricing(tp).items():
                    for kk, vv in v.items(): pr.setdefault(k, {}).setdefault(kk, vv)
                if any("rate" in v for v in pr.values()): break
        single = pr.pop("_single", {})
        for tm, v in info.items():
            extra = pr.get(tm, {})
            if "rate" not in extra and len(info) == 1 and single: extra = {**extra, **single}
            out[f"{corp}|{tm}"] = {**v, **extra, "res_rcept": r["rcept_no"], "prc": [p["rcept_no"] for p in cand[::-1][:2]]}
    return out


def fix_pass(cache):
    """확정금리가 비어 있는 회차: 저장해 둔 발행조건확정 접수번호로 금리만 다시 파싱 (목록 조회 없음)"""
    groups = {}
    for k, v in cache.items():
        if "rate" not in v and v.get("prc"):
            groups.setdefault(tuple(v["prc"]), []).append(k)
    def one(item):
        prcs, keys = item
        pr = {}
        for p in prcs:
            t = doc_text(p)
            if t:
                for kk, vv in parse_pricing(t).items():
                    for a, b in vv.items(): pr.setdefault(kk, {}).setdefault(a, b)
            if any("rate" in v for k2, v in pr.items() if k2 != "_single"): break
        return keys, pr
    with ThreadPoolExecutor(10) as ex:
        for keys, pr in ex.map(one, groups.items()):
            single = pr.pop("_single", {})
            for k in keys:
                tm = k.split("|", 1)[1]
                e = pr.get(tm) or (single if len(keys) == 1 else {})
                for a, b in e.items(): cache[k].setdefault(a, b)
    print("[bdocs] 금리 보정 대상", len(groups))


if __name__ == "__main__":
    if os.environ.get("BD_FIX"):
        path = os.path.join(RAW, "bond_docs.json"); cache = json.load(open(path))
        fix_pass(cache); json.dump(cache, open(path, "w"), ensure_ascii=False); sys.exit(0)
    bonds = json.load(open(os.path.join(RAW, "bonds.json")))
    since = f"{START[:4]}-{START[4:6]}-{START[6:]}"
    path = os.path.join(RAW, "bond_docs.json")
    cache = json.load(open(path)) if os.path.exists(path) else {}
    for b in bonds:
        if f"{b['corp_code']}|{b['tm']}" in cache and "rate" in cache[f"{b['corp_code']}|{b['tm']}"] and not os.environ.get("BD_REDO"): continue
        if (b.get("pay") or "") >= since and "기업어음" not in (b.get("kind") or "") and not any(x in (b.get("kind") or "") for x in ("전환", "신주인수권", "교환")):
            try: PAYS.setdefault(b["corp_code"], set()).add(dt.date.fromisoformat(b["pay"]))
            except ValueError: pass
    path = os.path.join(RAW, "bond_docs.json")
    cache = json.load(open(path)) if os.path.exists(path) else {}
    done = {}
    for k, v in cache.items(): done.setdefault(k.split("|")[0], []).append("rate" in v)
    corps = sorted(PAYS)
    print("[bdocs] 발행사", len(corps), flush=True)
    n = 0
    with ThreadPoolExecutor(int(os.environ.get("BD_THREADS", "6"))) as ex:
        for r in ex.map(work, corps):
            for k, v in r.items():
                if k not in cache or "rate" in v or "rate" not in cache[k]: cache[k] = v
            n += 1
            if n % 20 == 0:
                json.dump(cache, open(path, "w"), ensure_ascii=False); print("[bdocs]", n, len(cache), flush=True)
    json.dump(cache, open(path, "w"), ensure_ascii=False)
    print("[bdocs] 완료", len(cache))
