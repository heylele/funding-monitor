"""만기·풋 도래 의무(회사채·CB/BW/EB)를 기업 단위로 모으는 공통 로직

build.py(대시보드 집계)와 collectors/dart_health.py(대상 기업 재무·공시 수집)가 같이 쓴다.
- 일반 회사채(공모·사모): 금융위·예탁원 채권기본정보(ksd_bonds.json) 잔존 종목, 잔액 기준
- 메자닌: DART 발행결정(mezz.json)의 만기일·풋 개시일. 예탁원 CB/EB/BW 종목과 발행사·회차로 맞춰
  잔액을 가져오고, 잔액이 0이면(전환·상환 완료) 뺀다. 못 맞추면 발행액을 쓰고 '발행액 기준'으로 표시
- 풋은 첫 개시일 이후 3개월마다 행사 가능하다고 가정(국내 사모 CB 관행). 정확한 주기는 원문 확인 필요
"""
import datetime as dt, json, os, re

ROOT = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(ROOT, "data", "raw")
EOK = 1e8
_FIN = re.compile(r"(신한지주|뱅크|해상|코리안리|재보험|주택도시보증공사|은행|캐피탈|카드|증권|금융|투자|리스|생명|화재|손해보험|보험|저축|자산운용|파이낸|부동산투자회사|리츠|에이엠씨|대부|유동화|제\d+차|SPC)")


def load(f, d=None):
    p = os.path.join(RAW, f)
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else d


def norm(s):
    s = re.sub(r"\(주\)|㈜|주식회사|\(유\)|유한회사|\s|\.", "", s or "")
    return s.upper()


# ---- 발행사명 → DART 고유번호: 예탁원은 "에스케이하이닉스", DART는 "SK하이닉스"처럼 표기가 다르다
_ABC = dict(A="에이", B="비", C="씨", D="디", E="이", F="에프", G="지", H="에이치", I="아이", J="제이", K="케이", L="엘", M="엠", N="엔", O="오", P="피", Q="큐", R="알",
            S="에스", T="티", U="유", V="브이", W="더블유", X="엑스", Y="와이", Z="제트")


def hangul(s): return re.sub(r"[A-Z]", lambda m: _ABC[m[0]], norm(re.sub(r"\((구|신설).*?\)", "", s or "")))


# 글자 규칙으로 안 잡히는 이름 → DART 고유번호
ALIAS = {"삼성물산(구제일모직)": "00149655", "삼성물산": "00149655", "한국항공우주산업": "00309503", "코오롱인더스트리": "00795135", "아이파크현대산업개발": "01310269",
         "HDC현대산업개발": "01310269", "동원에프앤비": "00340917", "인베니": "00105101", "무림피앤피": "00119007", "예스이십사": "00362858", "에이치엘디앤아이한라": "00161116"}


class Names(dict):
    """이름이 그대로 없으면 영문을 한글로 풀어 비교하고, 후보가 하나(또는 상장사가 하나)일 때만 인정"""
    def __init__(self, by_name, by_code):
        super().__init__(by_name); self._h = {}
        for k, c in by_name.items(): self._h.setdefault(hangul(k), set()).add(c)
        self._bc = by_code

    def get(self, k, default=None):
        if k in ALIAS: return ALIAS[k]
        if k in self:
            c = self[k]
            if self._bc.get(c, ["", ""])[1]: return c
            li = [x for x in self._h.get(hangul(k), ()) if self._bc.get(x, ["", ""])[1]]   # 같은 이름의 옛 비상장 법인 대신 상장사
            return li[0] if len(li) == 1 else c
        if not k: return default
        c = self._h.get(hangul(k), ())
        if len(c) > 1: c = [x for x in c if self._bc.get(x, ["", ""])[1]]
        return next(iter(c)) if len(c) == 1 else default


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year; m += 1
    last = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m, min(d.day, last))


def month_end(d, n=0):
    first = add_months(d.replace(day=1), n + 1)
    return first - dt.timedelta(days=1)


def okd(s):
    try: dt.date.fromisoformat(s); return True
    except Exception: return False


def kdate(s):
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if s and len(s) == 8 else None


def grade_of(gs):
    if not gs: return None
    from collections import Counter
    return Counter(gs).most_common(1)[0][0]


def _ksd_no(nm):
    m = re.search(r"(\d+)\s*(?:-\d+)?\s*(?:CB|BW|EB|\(|$)", nm or "")
    return m.group(1) if m else None


def obligations(today=None, months=3):
    """today 가 속한 달 1일 ~ (months-1)개월 뒤 말일 사이의 도래 이벤트 목록"""
    today = today or dt.date.today()
    start = today.replace(day=1)
    end = month_end(today, months - 1)
    S, E, T = start.isoformat(), end.isoformat(), today.isoformat()
    ksd = load("ksd_bonds.json", {}) or {}
    live = (load("ksd_live.json", {}) or {}).get("bal", {})
    mezz = load("mezz.json", []) or []
    docs = load("mezz_docs.json", {}) or {}
    mezz = [dict(m, **docs.get(m.get("rcept_no"), {})) for m in mezz]   # 풋 개시일 등 원문 파싱값 결합
    out = []

    # ---- 메자닌 잔액 매칭용 예탁원 CB/EB/BW 색인
    eq_idx, by_iss = {}, {}
    for r in ksd.values():
        if (r.get("eq") or "") in ("CB", "EB", "분리형BW", "비분리형BW"):   # 잔존 여부와 무관하게 색인(소멸 종목 판별용)
            no = _ksd_no(r.get("nm"))
            if no: eq_idx.setdefault((norm(r.get("isur")), no), []).append(r)
            by_iss.setdefault(norm(r.get("isur")), []).append(r)
    used = set()

    # ---- 메자닌(DART)
    for m in mezz:
        if not m.get("amt") or m.get("type") not in ("CB", "BW", "EB"): continue
        mat = m.get("mat") if okd(m.get("mat")) else None
        if mat and mat < T: continue
        pf = m.get("put_from") if okd(m.get("put_from")) else None
        evs = []
        if mat and S <= mat <= E: evs.append(("만기", mat, True))
        if pf and (not mat or pf < mat):
            d = dt.date.fromisoformat(pf); k = 0
            while d.isoformat() <= E and k < 200:
                if d.isoformat() >= max(S, T) and (not mat or d.isoformat() < mat):
                    evs.append(("풋", d.isoformat(), k == 0)); break   # 기간 내 첫 행사 가능일 하나만
                k += 1; d = add_months(dt.date.fromisoformat(pf), 3 * k)
        if not evs: continue
        rows = eq_idx.get((norm(m["corp"]), str(m.get("tm") or "").strip()), [])
        if not rows and okd(m.get("pay")):   # 회차 표기가 다르면 발행일(±5일)로 맞춘다
            p0 = dt.date.fromisoformat(m["pay"])
            rows = [r for r in by_iss.get(norm(m["corp"]), []) if kdate(r.get("iss")) and okd(kdate(r.get("iss"))) and abs((dt.date.fromisoformat(kdate(r["iss"])) - p0).days) <= 5]
        bal, basis = None, "발행액"
        if rows:
            # 최신 잔존 스냅샷에 없으면 전환·상환으로 소멸한 것으로 본다(잔액 0)
            bal = sum((live.get(r["isin"]) or 0) if r["isin"] in live else 0 for r in rows)
            basis = "잔액"
            used.update(r["isin"] for r in rows)
            if bal <= 0: continue
        amt = bal if bal is not None else m["amt"]
        for kind, d, exact in evs:
            out.append({"key": m["corp_code"], "corp_code": m["corp_code"], "corp": m["corp"], "cls": m.get("cls"),
                        "prod": m["type"], "ev": kind, "d": d, "exact": exact, "amt": round(amt / EOK, 1), "basis": basis,
                        "tm": m.get("tm"), "px": m.get("px"), "floor": m.get("floor"), "mat": mat, "rcept": m.get("rcept_no"),
                        "offr": "공모" if m.get("method") == "공모" else "사모", "grade": None, "fin": bool(_FIN.search(m["corp"]))})

    # ---- 예탁원: 일반 회사채 + DART에서 못 맞춘 CB/EB/BW 만기
    for r in ksd.values():
        if r["isin"] not in live or r["isin"] in used: continue
        exp = kdate(r.get("exp"))
        if not exp or not (S <= exp <= E) or exp < T: continue
        eq = r.get("eq") or "주식관련해당사항없음"
        kind = r.get("kind") or ""
        isur = r.get("isur") or ""
        if kind == "일반회사채":
            prod = "회사채" if eq in ("주식관련해당사항없음", "") else ("CB" if eq == "CB" else "EB" if eq == "EB" else "BW" if "BW" in eq else "회사채")
            fin = bool(_FIN.search(isur))
        elif kind == "금융채" and re.search(r"카드|캐피탈|리스|파이낸|할부", isur):
            prod, fin = "여전채", True
        else:
            continue
        bal = live[r["isin"]] if live[r["isin"]] is not None else r["amt"]
        if not bal or bal <= 0: continue
        out.append({"key": "N:" + norm(isur), "corp_code": None, "corp": isur, "cls": None, "prod": prod, "ev": "만기", "d": exp,
                    "exact": True, "amt": round(bal / EOK, 1), "basis": "잔액", "tm": r.get("nm"), "isin": r["isin"],
                    "offr": "공모" if r.get("offr") == "공모" else "사모", "grade": grade_of(r.get("gr")), "fin": fin,
                    "rank": r.get("rank"), "cpn": r.get("cpn")})
    return out, S, E
