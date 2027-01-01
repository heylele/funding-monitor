"""니치 레이더 · 선제 접촉 리스트 (build.py 가 호출)

니치 = 자금 수요는 있는데(차환 압력) 공급이 비었고(발행 감소·경쟁 약화) 보상이 큰(스프레드) 구간.
점수(각 0~100, 단순 평균):
  need  차환 압력 = 앞으로 12개월 만기·풋 ÷ 최근 12개월 발행. 0.4배 이하 0점, 1.2배 이상 100점
  gap   공급 공백 = 발행액 전년비(+20% 이상 0점, -60% 이하 100점). 수요예측이 있으면 경쟁률이 과거보다 낮을수록 가점(반반)
  prem  보상     = 최근 12개월 스프레드 중앙값이 같은 구간의 과거 분포에서 몇 % 지점인지
발행 감소가 '공급 공백' 때문인지 '기업이 발행할 필요가 없어서'인지는 이 숫자로 구분되지 않는다 → 선별용.
"""
import bisect, collections, datetime as dt, json, os, re, statistics

import duelib

EOK = 1e8
ROOT = os.path.dirname(os.path.abspath(__file__))
HIST = os.path.join(ROOT, "data", "raw", "niche_hist.json")
MIN_N = 5        # 중앙값·전년비를 낼 최소 건수
CONTACT_MIN = 50  # 선제 접촉 리스트 최소 도래액(억)


def _d(s):
    try: return dt.date.fromisoformat(s)
    except Exception: return None


def _iso_add(d, months): return duelib.add_months(d, months).isoformat()
def _clip(x): return max(0.0, min(100.0, x))
def _med(xs): return statistics.median(xs) if xs else None
def is_pcbo(nm): return bool(re.search(r"P-?CBO", nm or "", re.I))


KSIC = [(10, 12, "음식료"), (13, 15, "섬유·의류"), (16, 18, "목재·종이"), (19, 19, "정유"), (20, 20, "화학"), (21, 21, "제약·바이오"), (22, 23, "고무·비금속"),
        (24, 25, "철강·금속"), (26, 26, "반도체·전자부품"), (27, 27, "의료·정밀기기"), (28, 28, "전기장비·2차전지"), (29, 29, "기계"), (30, 30, "자동차"), (31, 31, "조선·기타운송"),
        (32, 34, "기타 제조"), (35, 39, "에너지·환경"), (41, 42, "건설"), (45, 47, "유통"), (49, 52, "운송·물류"), (55, 56, "숙박·외식"), (58, 63, "SW·콘텐츠·통신"),
        (64, 66, "금융·지주"), (68, 68, "부동산"), (70, 73, "연구·전문서비스"), (74, 99, "기타 서비스"), (1, 9, "농림·광업")]


def ksic(code):
    """표준산업분류 앞 두 자리 → 묶음 이름. 지주회사는 '금융·지주'로 잡힌다"""
    try: n = int(str(code)[:2])
    except (TypeError, ValueError): return None
    return next((nm for a, b, nm in KSIC if a <= n <= b), None)


# ------------------------------------------------------------------ 구간 정의
PUB_T = [("2년 이하", 0, 2.2), ("3년", 2.2, 4.2), ("5년 이상", 4.2, 99)]


def seg_pub(b, cat):
    g, t = b.get("gb"), b.get("ten")
    if cat == "bond_cap":
        return None if not g else "cap_AA" if g in ("AAA", "AA") else "cap_A"
    if cat not in ("bond_gen", "bond_fin") or not g or t is None: return None
    if g == "AAA": return "pub_AAA"
    if g == "BBB 이하": return "pub_BBB"     # 건수가 적어 만기를 나누지 않음
    i = next(i for i, (_, lo, hi) in enumerate(PUB_T) if lo <= t < hi)
    return f"pub_{g}_{i}"


def seg_prv(amt, ten, rank):
    if ten is None: return None
    if ten > 10 or (rank and rank != "선순위"): return "prv_hyb"
    return "prv_s" if amt < 50 else "prv_m" if amt < 300 else "prv_l" if amt < 1000 else "prv_x"


def seg_mez(m):
    if m["type"] == "EB": return "mz_eb"
    if m["cls"] == "E": return "mz_un"
    if m["type"] == "BW": return "mz_bw"
    if m["cls"] == "Y": return "mz_ks"
    return "mz_kq_s" if m["amt"] / EOK < 100 else "mz_kq_l"


SEGS = [("pub_AAA", "공모채", "AAA 선순위")]
SEGS += [(f"pub_{g}_{i}", "공모채", f"{g} 선순위 {t[0]}") for g in ("AA", "A") for i, t in enumerate(PUB_T)]
SEGS += [("pub_BBB", "공모채", "BBB 이하 선순위"), ("cap_AA", "공모채", "자본성 AA 이상 (신종·코코·후순위)"), ("cap_A", "공모채", "자본성 A 이하 (신종·코코·후순위)"),
         ("prv_s", "사모채", "사모채 50억 미만"), ("prv_m", "사모채", "사모채 50억~300억"), ("prv_l", "사모채", "사모채 300억~1,000억"),
         ("prv_x", "사모채", "사모채 1,000억 이상"), ("prv_hyb", "사모채", "사모 신종·후순위·초장기"),
         ("mz_kq_s", "메자닌", "코스닥 CB 100억 미만"), ("mz_kq_l", "메자닌", "코스닥 CB 100억 이상"), ("mz_ks", "메자닌", "코스피 CB"),
         ("mz_un", "메자닌", "비상장 CB·BW"), ("mz_bw", "메자닌", "상장 BW"), ("mz_eb", "메자닌", "EB (상장·비상장)")]


# ------------------------------------------------------------------ 레이더
def radar(rows, T, hist_start, due_now=None):
    """rows: seg → [(발행일, 금액억, 스프레드bp, 경쟁률, 실질만기일, 잔액억 또는 None, 금리%)]"""
    t, out = T.isoformat(), []
    a12, a24, f12 = _iso_add(T, -12), _iso_add(T, -24), _iso_add(T, 12)
    for sid, grp, name in SEGS:
        R = rows.get(sid, [])
        cur = [r for r in R if a12 < r[0] <= t]
        prv = [r for r in R if a24 < r[0] <= a12]
        ca, pa = sum(r[1] for r in cur), sum(r[1] for r in prv)
        due = sum((r[5] if r[5] is not None else r[1]) for r in R if r[0] <= t and r[4] and t < r[4] <= f12)
        if due_now is not None and sid.startswith("mz"): due = due_now.get(sid, 0.0)
        # 과거 분포: 월 단위로 굴린 12개월 창의 중앙값
        hs, hc, k = [], [], 1
        while True:
            e = duelib.add_months(T, -k)
            if duelib.add_months(e, -12) < hist_start or k > 60: break
            w = [r for r in R if _iso_add(e, -12) < r[0] <= e.isoformat()]
            s, c = [r[2] for r in w if r[2] is not None], [r[3] for r in w if r[3] is not None]
            if len(s) >= MIN_N: hs.append(_med(s))
            if len(c) >= MIN_N: hc.append(_med(c))
            k += 1
        s, c = [r[2] for r in cur if r[2] is not None], [r[3] for r in cur if r[3] is not None]
        sp, cp = (_med(s) if len(s) >= MIN_N else None), (_med(c) if len(c) >= MIN_N else None)
        ys = [r[6] for r in cur if r[6] is not None]
        ps, pc = [r[2] for r in prv if r[2] is not None], [r[3] for r in prv if r[3] is not None]
        ratio = due / ca if ca else None
        chg = (ca / pa - 1) * 100 if pa and len(prv) >= MIN_N else None
        need = None if ratio is None and not due else 100.0 if ratio is None else _clip((ratio - 0.4) / 0.8 * 100)
        g1 = None if chg is None else _clip((20 - chg) / 80 * 100)
        g2 = None if cp is None or len(hc) < 12 else 100 - 100 * sum(x <= cp for x in hc) / len(hc)
        gap = None if g1 is None else g1 if g2 is None else (g1 + g2) / 2
        prem = None if sp is None or len(hs) < 12 else 100 * sum(x <= sp for x in hs) / len(hs)
        parts = [x for x in (need, gap, prem) if x is not None]
        r0 = lambda x, n=0: None if x is None else round(x, n)
        out.append({"id": sid, "grp": grp, "nm": name, "n": len(cur), "n0": len(prv), "amt": round(ca), "amt0": round(pa), "chg": r0(chg),
                    "due": round(due), "ratio": r0(ratio, 2), "yld": r0(_med(ys), 2) if len(ys) >= MIN_N else None, "spr": r0(sp), "spr0": r0(_med(ps)) if len(ps) >= MIN_N else None,
                    "comp": r0(cp, 2), "comp0": r0(_med(pc), 2) if len(pc) >= MIN_N else None,
                    "need": r0(need), "gap": r0(gap), "prem": r0(prem),
                    "score": r0(sum(parts) / len(parts)) if len(parts) >= 2 else None, "thin": len(parts) < 3 or len(cur) < 10})
    return out


# ------------------------------------------------------------------ 재무 기초체력 (현금/도래액은 '자금 필요'로 따로 본다)
def basic_risk(f, ev, grade):
    sc, rs = 0, []
    def add(p, t, c):
        nonlocal sc
        sc += p; rs.append([t, c])
    for e in [e for e in ev if e["lvl"] == "red"][:2]: add(5, re.sub(r"\s+", " ", e["nm"])[:26], "red")
    na = sum(e["lvl"] == "amber" for e in ev)
    if na: add(1, f"주의 공시 {na}건", "amber")
    f = f or {}
    eq, cap = f.get("eq"), f.get("cap")
    if eq is not None:
        if eq <= 0: add(4, "완전자본잠식", "red")
        elif cap and eq < cap: add(2, "부분 자본잠식", "red")
    if f.get("ca") is not None and f.get("cl"):
        cr = f["ca"] / f["cl"]
        if cr < 0.5: add(2, f"유동비율 {cr*100:.0f}%", "red")
        elif cr < 1: add(1, f"유동비율 {cr*100:.0f}%", "amber")
    if f.get("liab") is not None and eq and eq > 0:
        dr = f["liab"] / eq
        if dr > 4: add(2, f"부채비율 {dr*100:.0f}%", "red")
        elif dr > 2: add(1, f"부채비율 {dr*100:.0f}%", "amber")
    if f.get("op") is not None and f["op"] < 0: add(1, "영업적자(누적)", "amber")
    if re.match(r"(BBB|BB|B|C|D)", grade or ""): add(1, "등급 " + grade, "amber")
    return sc, rs


def build(today, bonds, bcat, mezz, prv_rows, rates_on, health, by_name, by_code, grade_by_code, cls_by_code, listed, PX, pnorm, industry=None):
    T = today
    t = T.isoformat()
    industry = industry or {}
    def ind(code): return ksic(industry.get(code or ""))
    live = (duelib.load("ksd_live.json", {}) or {}).get("bal", {})

    # ---- 구간별 발행 행
    rows = collections.defaultdict(list)
    for b in bonds:
        if not b.get("pay") or b["pay"] > t: continue
        s = seg_pub(b, bcat(b))
        if s: rows[s].append((b["pay"], b["amt"] / EOK, b.get("spr"), b.get("comp"), b.get("mat"), None, b.get("r")))
    prv = []
    for iss, exp, r in prv_rows:          # 예탁원 일반회사채 사모, 주식연계 제외
        if iss > t or not r.get("amt") or is_pcbo(r.get("nm")) or duelib._FIN.search(r.get("isur") or ""): continue
        di, de = _d(iss), _d(exp)
        if not di or not de: continue
        ten, a = (de - di).days / 365.25, r["amt"] / EOK
        cpn = r.get("cpn") if r.get("cpn") and 0 < r["cpn"] < 25 else None
        k = rates_on(iss, ten) if cpn else None
        spr = round((cpn - k) * 100) if cpn and k is not None else None
        s = seg_prv(a, ten, r.get("rank"))
        bal = (live[r["isin"]] if live[r["isin"]] is not None else r["amt"]) / EOK if r["isin"] in live else 0.0
        rows[s].append((iss, a, spr, None, exp, bal, cpn))
        if iss > _iso_add(T, -12):
            prv.append({"d": iss, "corp": r.get("isur"), "nm": r.get("nm"), "amt": round(a, 1), "r": cpn, "ten": round(ten, 1), "mat": exp, "spr": spr, "seg": s,
                        "ind": ind(by_name.get(duelib.norm(r.get("isur"))))})
    prv.sort(key=lambda x: x["d"], reverse=True)
    seg_of, ind_of = {}, {}
    for m in mezz:
        d = m.get("pay") or m.get("board")
        if not d or not m.get("amt") or m.get("type") not in ("CB", "BW", "EB"): continue
        s = seg_mez(m); seg_of[m["rcept_no"]] = s
        if d > _iso_add(T, -13): ind_of[m["rcept_no"]] = ind(m["corp_code"])
        if d > t or m.get("ovs_amt"): continue
        aa = rates_on(d, None)   # 회사채 AA- 3년
        y = m.get("ytm") if m.get("ytm") is not None and m["ytm"] <= 30 else None
        eff = m.get("put_from") if m.get("put_from") and (not m.get("mat") or m["put_from"] < m["mat"]) else m.get("mat")
        rows[s].append((d, m["amt"] / EOK, round((y - aa) * 100) if y is not None and aa is not None else None, None, eff, None, y))

    # 메자닌 차환 압력: 예탁원 잔액으로 맞춘 만기·첫 풋(duelib), 내가격(현재가 ≥ 최초 전환가)은 전환 가능성이 높아 뺀다
    obs, _, _ = duelib.obligations(T, 13)
    mz_due, seen = collections.defaultdict(float), set()
    for o in sorted(obs, key=lambda o: o["d"]):
        if o["prod"] not in ("CB", "BW", "EB") or not o.get("exact") or o.get("rcept") in seen or not (t < o["d"] <= _iso_add(T, 12)): continue
        s = seg_of.get(o.get("rcept"))
        if not s: continue
        seen.add(o["rcept"])
        q = PX.get(pnorm(o["corp"])) if o["prod"] != "EB" else None
        if q and o.get("px") and q[1] >= o["px"]: continue
        mz_due[s] += o["amt"]

    H0 = dt.date(2019, 1, 1)
    def run(day):
        a = radar({k: v for k, v in rows.items() if not k.startswith("prv")}, day, H0, mz_due)
        p = {x["id"]: x for x in radar({k: v for k, v in rows.items() if k.startswith("prv")}, day, dt.date(2020, 7, 1))}
        return [p[x["id"]] if x["id"].startswith("prv") else x for x in a]
    rd = run(T)
    wk = {x["id"]: x["score"] for x in run(T - dt.timedelta(days=7))}
    for x in rd: x["score7"] = wk.get(x["id"])

    # ---- 기업별 최근 조달 이력
    last = collections.defaultdict(list)   # key → [(일자, 상품, 금액, 금리, 공모여부)]
    def ck(code, nm): return code or by_name.get(duelib.norm(nm)) or "N:" + duelib.norm(nm)
    for b in bonds:
        if b.get("pay") and b["pay"] <= t and bcat(b) != "cp":
            last[ck(b["corp_code"], b["corp"])].append((b["pay"], "공모채", b["amt"] / EOK, b.get("r")))
    for iss, exp, r in prv_rows:
        if iss <= t and r.get("amt") and not is_pcbo(r.get("nm")):
            last[ck(None, r.get("isur"))].append((iss, "사모채", r["amt"] / EOK, r.get("cpn")))
    for m in mezz:
        d = m.get("pay") or m.get("board")
        if d and m.get("amt") and d <= t: last[ck(m["corp_code"], m["corp"])].append((d, m["type"], m["amt"] / EOK, m.get("ytm")))

    # ---- 선제 접촉: 3~12개월 안 만기·풋
    lo, hi = _iso_add(T, 3), _iso_add(T, 12)
    grp = {}
    for o in obs:
        if o["fin"] or is_pcbo(o.get("tm")) or not (lo <= o["d"] <= hi): continue
        k = ck(o["corp_code"], o["corp"])
        g = grp.setdefault(k, {"o": o, "items": []})
        cur = PX.get(pnorm(o["corp"])) if o["prod"] in ("CB", "BW") else None
        g["items"].append({"d": o["d"], "ev": o["ev"], "prod": o["prod"], "amt": o["amt"], "basis": o["basis"], "offr": o["offr"], "rcept": o.get("rcept"),
                           "px": o.get("px"), "floor": o.get("floor"), "cur": cur[1] if cur else None, "gr": o.get("grade")})
    y1 = _iso_add(T, -12)
    cons = []
    for k, g in grp.items():
        its = sorted(g["items"], key=lambda x: x["d"]); need = sum(x["amt"] for x in its)
        if need < CONTACT_MIN: continue
        code = None if k.startswith("N:") else k
        nm, sc_ = by_code.get(code, [g["o"]["corp"], ""]) if code else (g["o"]["corp"], "")
        cl = cls_by_code.get(code) or g["o"].get("cls")
        grade = grade_by_code.get(k)
        h = health.get(code or "", {}); f = h.get("fin")
        f = {a: (round(v / EOK, 1) if isinstance(v, (int, float)) else v) for a, v in f.items()} if f else None
        ev = [dict(e, lvl="amber") if re.search(r"해제|해소|철회|취하|기각|취소", e["nm"]) else e for e in h.get("ev", [])]
        risk, why = basic_risk(f, ev, grade)
        cash = f["cash"] + (f.get("stfin") or 0) if f and f.get("cash") is not None else None
        cov = cash / need if cash is not None and need else None
        L = sorted(last.get(k, []), key=lambda x: x[0], reverse=True)
        pub12 = any(x[1] == "공모채" and x[0] > y1 for x in L); pubever = any(x[1] == "공모채" for x in L); any12 = any(x[0] > y1 for x in L)
        win = "공모 이용 중" if pub12 else "최근 12개월 조달 없음" if not any12 else "공모 → 사모·메자닌" if pubever else "사모·메자닌만"
        if not f: tier = "재무 확인 필요"
        elif risk >= 3: tier = "위험 점검"
        elif cov is not None and cov >= 2: tier = "자금 여유"
        elif win in ("최근 12개월 조달 없음", "공모 → 사모·메자닌"): tier = "우선 접촉"
        else: tier = "일반"
        prods = {}
        for x in L:
            if x[1] not in prods and x[3] is not None: prods[x[1]] = [x[0], round(x[2]), round(x[3], 2)]
        ref = next((x for x in L if x[3] and x[0] > _iso_add(T, -24)), None)
        # 내가격 메자닌은 풋 대신 전환될 가능성이 높아 실제 자금 수요에서 빠질 수 있음
        itm = sum(x["amt"] for x in its if x["ev"] == "풋" and x.get("cur") and x.get("px") and x["cur"] >= x["px"])
        cons.append({"k": k, "code": code, "corp": nm, "mk": listed.get(cl) if cl else ("상장" if sc_ else "비상장"), "grade": grade, "ind": ind(code), "need": round(need), "itm": round(itm),
                     "d0": its[0]["d"], "items": its[:12], "nit": len(its), "f": f, "h_asof": h.get("asof"), "ev": ev[:6], "risk": risk, "why": why,
                     "cash": round(cash) if cash is not None else None, "cov": round(cov, 2) if cov is not None else None,
                     "win": win, "tier": tier, "prods": prods, "ref": [ref[1], ref[0], round(ref[3], 2)] if ref else None})
    order = {"우선 접촉": 0, "일반": 1, "재무 확인 필요": 2, "위험 점검": 3, "자금 여유": 4}
    cons.sort(key=lambda c: (order[c["tier"]], -c["need"]))

    # ---- 전일 대비(직전 갱신 기록)
    hist = json.load(open(HIST, encoding="utf-8")) if os.path.exists(HIST) else {}
    pd = max((d for d in hist if d < t), default=None)
    pri = [c["k"] for c in cons if c["tier"] == "우선 접촉"]
    newp = [c["k"] for c in cons if c["tier"] == "우선 접촉" and c["k"] not in set(hist[pd]["pri"])] if pd else None
    hist[t] = {"pri": pri}
    hist = {d: hist[d] for d in sorted(hist)[-40:]}
    json.dump(hist, open(HIST, "w", encoding="utf-8"), ensure_ascii=False)
    return {"radar": rd, "contacts": cons, "from": lo, "to": hi, "prv": prv, "seg": {r: s for r, s in seg_of.items() if r in ind_of}, "ind": {r: i for r, i in ind_of.items() if i}, "prev": pd, "new_pri": newp}
