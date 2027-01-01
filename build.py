"""raw → docs/data.json (대시보드용 집계 + 특이점 플래그)"""
import datetime as dt, json, os, statistics, collections

ROOT = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(ROOT, "data", "raw")
OUT = os.path.join(ROOT, "docs")
os.makedirs(OUT, exist_ok=True)
TODAY = dt.date.today().isoformat()
load = lambda f, d=None: json.load(open(os.path.join(RAW, f))) if os.path.exists(os.path.join(RAW, f)) else d
EOK = 1e8  # 억원

EXCL = ("전환", "신주인수권", "교환")  # 공모 메자닌은 메자닌(B001)에서 집계

def bcat(b):
    k = b.get("kind") or ""
    if "기업어음" in k: return "cp"
    if any(x in k for x in ("신종자본", "조건부자본", "후순위")): return "bond_cap"
    return "bond_fin" if b["fin"] else "bond_gen"
CAT_NM = {"bond_gen": "선순위(일반)", "bond_fin": "선순위(금융사)", "bond_cap": "자본성(신종·코코·후순위)", "cp": "공모 CP"}
import re, importlib.util
_FIN = re.compile(r"(신한지주|뱅크|해상|코리안리|재보험|주택도시보증공사|은행|캐피탈|카드|증권|금융|투자|리스|생명|화재|손해보험|보험|저축|자산운용|파이낸|부동산투자회사|리츠|에이엠씨|대부)")
bonds = [dict(b, fin=bool(_FIN.search(b["corp"]))) for b in load("bonds.json", []) if not any(x in (b.get("kind") or "") for x in EXCL) and b.get("pay")]
mezz = load("mezz.json", [])
rates = load("rates.json", [])
ecos_q = load("ecos_bond_q.json", [])
docs = load("mezz_docs.json", {})
def _okd(s):
    try: dt.date.fromisoformat(s); return True
    except Exception: return False
for m in mezz:
    m.update(docs.get(m["rcept_no"], {}))
    for k in ("put_from", "conv_from", "pay", "board", "mat"):
        if m.get(k) and not _okd(m[k]): m[k] = None
LISTED = {"Y": "코스피", "K": "코스닥", "N": "코넥스", "E": "비상장"}

# ---------------------------------------------------------------- 공모채 원문(등급·확정금리·민평 대비) 결합
bdocs = load("bond_docs.json", {})
book = load("bond_book.json", {})
rate_by_d = {r["d"]: r for r in rates}
_rd = sorted(rate_by_d)
import bisect
def ktb_on(d, ten):
    i = bisect.bisect_right(_rd, d) - 1
    if i < 0: return None
    r = rate_by_d[_rd[i]]
    k = "ktb1" if ten <= 1.5 else "ktb3" if ten <= 4 else "ktb5" if ten <= 7 else "ktb10"
    return r.get(k)
def gbucket(gs):
    if not gs: return None
    g = collections.Counter(gs).most_common(1)[0][0]
    if g.startswith("AAA"): return "AAA"
    if g.startswith("AA"): return "AA"
    if g.startswith("BBB") or g.startswith("BB") or g.startswith("B") or g.startswith("C"): return "BBB 이하"
    if g.startswith("A") and not g[1:2].isdigit(): return "A"
    return None
for bd in bonds:
    x = bdocs.get(f"{bd['corp_code']}|{bd['tm']}", {})
    bd["grade"] = collections.Counter(x["grades"]).most_common(1)[0][0] if x.get("grades") else None
    bd["gb"] = gbucket(x.get("grades"))
    vm = x.get("vs_mp")
    # 자본성 증권은 국고채 기준 가산이 섞여 있어 민평 대비 지표에서 제외, ±100bp 밖은 파싱 오류로 간주
    bd["vs_mp"] = vm if vm is not None and abs(vm) <= 100 and not any(k in (bd.get("kind") or "") for k in ("신종자본", "조건부자본", "후순위")) else None
    bd["inst_n"] = x.get("inst_n")
    r = x.get("rate")
    if r is None:
        try: r = float(str(bd.get("rate") or "").replace("%", ""))
        except ValueError: r = None
    bd["r"] = r if r and 0 < r < 25 else None
    try: bd["ten"] = round((dt.date.fromisoformat(bd["mat"]) - dt.date.fromisoformat(bd["pay"])).days / 365.25, 1)
    except Exception: bd["ten"] = None
    k = ktb_on(bd["pay"], bd["ten"]) if bd["r"] and bd["ten"] else None
    bd["spr"] = round((bd["r"] - k) * 100) if k is not None else None
    bk = book.get(f"{bd['corp_code']}|{bd['tm']}", {})
    if bk.get("comp") and bk.get("demand"):
        # 표 단위(억원/백만원)를 발행금액과 맞는 쪽으로 판정: 최초 모집 대비 최종 발행이 0.5~4배인 단위 채택
        amt_e = bd["amt"] / EOK; u = None
        for cu in (bk.get("unit", 1e8), 1e8, 1e6):
            init_c = bk["demand"] * cu / EOK / bk["comp"]
            if init_c and 0.5 <= amt_e / init_c <= 4: u = cu; break
        if u is None: u = bk.get("unit", 1e8)
        bd["comp"] = bk["comp"]; bd["demand"] = round(bk["demand"] * u / EOK, 1); bd["n_bk"] = bk.get("n")
        init = bd["demand"] / bk["comp"] if bk["comp"] else None
        bd["init"] = round(init, 1) if init else None
        up = (bd["amt"] / EOK) / init if init else None
        bd["up"] = round(up, 2) if up and 0.5 <= up <= 4 else None   # 범위 밖이면 표 단위 판독 실패로 보고 비움
        if bd["up"] is None: bd["init"] = None

# ---------------------------------------------------------------- 일별 발행
daily = collections.defaultdict(lambda: collections.defaultdict(float))
for b in bonds:
    if not b.get("pay") or b["pay"] > TODAY: continue
    k = bcat(b)
    daily[b["pay"]][k] += b["amt"] / EOK
    daily[b["pay"]][k + "_n"] += 1
for m in mezz:
    d = m.get("pay") or m.get("board")
    if not d or not m.get("amt") or d > TODAY: continue
    grp = "U" if m["cls"] == "E" else "L"
    daily[d][f"{m['type']}_{grp}"] += m["amt"] / EOK
    daily[d][f"{m['type']}_{grp}_n"] += 1
daily_rows = [{"d": d, **{k: round(v, 1) for k, v in vals.items()}} for d, vals in sorted(daily.items()) if d >= "2019-01-01"]

# ---------------------------------------------------------------- 만기벽 (오늘 이후)
wall = collections.defaultdict(lambda: collections.defaultdict(float))
for b in bonds:
    if b.get("mat") and b["mat"] > TODAY:
        wall[b["mat"][:7]][bcat(b)] += b["amt"] / EOK
for m in mezz:
    if m.get("mat") and m["mat"] > TODAY and m.get("amt") and m["mat"] < "2045":
        wall[m["mat"][:7]][f"{m['type']}_{'U' if m['cls']=='E' else 'L'}"] += m["amt"] / EOK
wall_rows = [{"m": k, **{a: round(b, 1) for a, b in v.items()}} for k, v in sorted(wall.items())]

# 메자닌 전환·행사 개시 물량(오버행): 향후 개시분
over = collections.defaultdict(float)
for m in mezz:
    c = m.get("conv_from")
    if c and c > TODAY and m.get("amt") and m["type"] in ("CB", "BW") and m["cls"] != "E":
        over[c[:7]] += m["amt"] / EOK
over_rows = [{"m": k, "amt": round(v, 1)} for k, v in sorted(over.items())]
put = collections.defaultdict(float)
for m in mezz:
    p_ = m.get("put_from")
    if p_ and p_ > TODAY and m.get("amt") and (not m.get("mat") or p_ < m["mat"]):
        put[p_[:7]] += m["amt"] / EOK
put_rows = [{"m": k, "amt": round(v, 1)} for k, v in sorted(put.items())]

def inv_name(n):
    base = re.sub(r"\s*\(.*?\)", "", n).replace("주식회사", "").strip()
    return base + " (신탁·펀드)" if re.search(r"신탁업자|신탁재산|집합투자|펀드.{0,6}신탁", n) else base

def allot_s(m):
    a = m.get("allot") or []
    if not a: return ""
    nm = [n for n in dict.fromkeys(inv_name(x["name"]) for x in a) if not re.search(r"작\s*성\s*책\s*임|대\s*표\s*이\s*사", n)]
    if not nm: return ""
    return ", ".join(nm[:3]) + (f" 외 {len(nm)-3}" if len(nm) > 3 else "")

horizon = (dt.date.today() + dt.timedelta(days=550)).isoformat()
prices = load("prices.json", {})
PX = prices.get("px", {})
def pnorm(s): return re.sub(r"\(주\)|㈜|주식회사|\s", "", s or "").upper()
def price_of(m):
    if m["type"] == "EB":   # 교환대상 종목 주가
        tg = re.split(r"\s|보통주|우선주|기명식", m.get("target") or "")
        for cand in [x for x in tg if x][:2]:
            if pnorm(cand) in PX: return PX[pnorm(cand)][1], cand
        return None, None
    v = PX.get(pnorm(m["corp"]))
    return (v[1], m["corp"]) if v else (None, None)
over_deals = []
for m in mezz:
    c, p_ = m.get("conv_from"), m.get("put_from")
    if not m.get("amt") or m["type"] not in ("CB", "BW", "EB"): continue
    conv_in = bool(c and TODAY < c <= horizon)
    put_in = bool(p_ and TODAY < p_ <= horizon and (not m.get("mat") or p_ < m["mat"]))
    conv_open = bool(c and c <= TODAY and (m.get("mat") or "9999") > TODAY)   # 이미 전환 가능(만기 전)
    if not (conv_in or put_in or conv_open): continue
    cur, cur_nm = price_of(m) if m["cls"] != "E" else (None, None)
    px_ = m.get("px")
    gap = round((cur / px_ - 1) * 100, 1) if cur and px_ else None
    zone = None
    if gap is not None:
        fl = m.get("floor")
        zone = "내가격" if cur >= px_ else ("리픽싱 구간" if cur >= fl else "하한 아래") if fl else ("전환가 아래" if cur >= px_ * 0.7 else "전환가 70% 미만")
    over_deals.append({"conv": c, "put": p_ if (p_ and (not m.get("mat") or p_ < m["mat"])) else None, "conv_in": conv_in, "put_in": put_in, "conv_open": conv_open,
                       "corp": m["corp"], "cls": LISTED.get(m["cls"], m["cls"]), "type": m["type"], "tm": m.get("tm"),
                       "amt": round(m["amt"] / EOK, 1), "px": px_, "floor": m.get("floor"), "cur": cur, "gap": gap, "zone": zone,
                       "ratio": m.get("ratio"), "call": m.get("call_pct"), "mat": m.get("mat"), "inv": allot_s(m), "rcept": m["rcept_no"],
                       "board": m.get("board")})
over_deals.sort(key=lambda r: min([x for x in (r["conv"] if r["conv_in"] else None, r["put"] if r["put_in"] else None) if x] or ["9999"]))
price_asof = prices.get("asof")

# ---------------------------------------------------------------- 특이점 플래그
def ym(d): return d[:7] if d else ""
peer = collections.defaultdict(list)  # (유형, 상장여부, 분기) → 만기이자율
for m in mezz:
    d = m.get("pay") or m.get("board")
    if d and m.get("ytm") is not None:
        peer[(m["type"], m["cls"] == "E", d[:4] + str((int(d[5:7]) - 1) // 3))].append(m["ytm"])
issues_12m = collections.defaultdict(list)
for m in mezz:
    if m.get("board"): issues_12m[m["corp_code"]].append(m["board"])

def flags(m):
    f = []
    d = m.get("pay") or m.get("board") or ""
    cpn, ytm, amt = m.get("cpn"), m.get("ytm"), m.get("amt") or 0
    use = m.get("use") or {}
    tot = sum(use.values()) or amt
    if m.get("lt70") not in (None, "-", "", "해당사항 없음", "해당없음"):
        f.append(("리픽싱 70% 미만 허용", "red"))
    elif m.get("floor") and m.get("px") and m["floor"] / m["px"] < 0.7 - 1e-6:
        f.append(("리픽싱 하한 70% 미만", "red"))
    if use.get("채무상환", 0) / tot >= 0.5 if tot else False:
        f.append(("자금용도: 채무상환 50%↑", "amber"))
    if use.get("타법인증권", 0) / tot >= 0.5 if tot else False:
        f.append(("자금용도: 타법인증권 취득 50%↑", "amber"))
    if (m.get("ratio") or 0) >= 10:
        f.append((f"희석 {m['ratio']:.1f}% (발행주식 대비)", "red" if m["ratio"] >= 20 else "amber"))
    if cpn is not None and ytm is not None and ytm - cpn >= 3:
        f.append((f"만기이자율-표면 {ytm - cpn:.1f}%p", "amber"))
    if ytm is not None and ytm >= 8:
        f.append((f"고금리 YTM {ytm:.1f}%", "red"))
    if d:
        pk = (m["type"], m["cls"] == "E", d[:4] + str((int(d[5:7]) - 1) // 3))
        xs = peer.get(pk, [])
        if ytm is not None and len(xs) >= 8:
            med = statistics.median(xs)
            if ytm <= med - 2.5: f.append((f"동기 대비 저금리({ytm:.1f}% vs 중앙 {med:.1f}%)", "amber"))
    if m.get("mat") and d and m["mat"][:4].isdigit() and int(m["mat"][:4]) - int(d[:4]) >= 20:
        f.append(("영구·초장기 만기", "amber"))
    if m.get("bw_pay") and "대용" in m["bw_pay"]:
        f.append(("BW 대용납입", "gray"))
    if m.get("board") and m.get("pay"):
        gap = (dt.date.fromisoformat(m["pay"]) - dt.date.fromisoformat(m["board"])).days
        if gap >= 60: f.append((f"결의→납입 {gap}일 (납입 연기 의심)", "red" if gap >= 120 else "amber"))
    if m.get("call_insider"):
        f.append((f"콜옵션 최대주주측 행사 가능{' '+str(int(m['call_pct']))+'%' if m.get('call_pct') else ''}", "red" if (m.get("call_pct") or 0) >= 30 else "amber"))
    elif (m.get("call_pct") or 0) >= 50:
        f.append((f"콜옵션 {int(m['call_pct'])}%", "amber"))
    if m.get("put_from") and d and (dt.date.fromisoformat(m["put_from"]) - dt.date.fromisoformat(d)).days <= 380:
        f.append(("1년 내 풋 개시", "amber"))
    if m.get("ovs_amt"):
        f.append(("해외 발행", "gray"))
    if m.get("board"):
        b = dt.date.fromisoformat(m["board"])
        n = sum(1 for x in issues_12m[m["corp_code"]] if 0 <= (b - dt.date.fromisoformat(x)).days <= 365)
        if n >= 3: f.append((f"12개월 내 {n}회차 발행", "amber"))
    if m["type"] == "EB" and m.get("target") and "자기" in (m.get("target") or "") + (m.get("note") or ""):
        f.append(("자사주 교환 EB 가능성", "amber"))
    return f

deals = []
for m in sorted(mezz, key=lambda r: r.get("pay") or r.get("board") or "", reverse=True):
    d = m.get("pay") or m.get("board")
    if not d or d < "2019-01-01" or d > (dt.date.today() + dt.timedelta(days=45)).isoformat(): continue
    deals.append({"d": d, "board": m.get("board"), "corp": m["corp"], "cls": LISTED.get(m["cls"], m["cls"]), "type": m["type"],
                  "tm": m.get("tm"), "amt": round((m.get("amt") or 0) / EOK, 1), "cpn": m.get("cpn"), "ytm": m.get("ytm"),
                  "mat": m.get("mat"), "method": m.get("method"), "px": m.get("px"), "floor": m.get("floor"),
                  "ratio": m.get("ratio"), "use": {k: round(v / EOK, 1) for k, v in (m.get("use") or {}).items() if v},
                  "flags": flags(m), "rcept": m["rcept_no"], "rep": m.get("rep") if m.get("rep") not in (None, "-") else "",
                  "inv": allot_s(m), "inv_n": len(m.get("allot") or []), "call": m.get("call_pct"), "put": m.get("put_from")})

# ---------------------------------------------------------------- 메자닌 발행금리 추이 (연도 × 구분, 금액가중)
def mbucket(m):
    try:
        y = (dt.date.fromisoformat(m["mat"]) - dt.date.fromisoformat(m.get("pay") or m["board"])).days / 365.25
    except Exception:
        return None
    return "3년 이하" if y <= 3.05 else "3~5년" if y <= 5.05 else "5년 초과"

rate_acc = collections.defaultdict(lambda: [0.0, 0.0, 0.0, 0, 0, 0.0, 0.0])  # 금액, 금액×표면, 금액×만기, 건수, 제로쿠폰, Σ표면, Σ만기
for m in mezz:
    d = m.get("pay") or m.get("board")
    if not d or d < "2019" or d > TODAY or not m.get("amt") or m.get("ovs_amt") or m.get("ytm") is None or m.get("cpn") is None: continue
    if m["ytm"] > 30 or m["cpn"] > 30: continue
    dims = {"전체": "전체", "유형": m["type"], "시장": LISTED.get(m["cls"], m["cls"]), "만기": mbucket(m), "발행방식": "공모" if m.get("method") == "공모" else "사모"}
    for dim, g in dims.items():
        if not g: continue
        a = rate_acc[(d[:4], dim, g)]
        a[0] += m["amt"]; a[1] += m["amt"] * m["cpn"]; a[2] += m["amt"] * m["ytm"]; a[3] += 1; a[4] += m["cpn"] == 0; a[5] += m["cpn"]; a[6] += m["ytm"]
mezz_rates = [{"y": y, "dim": dim, "g": g, "cpn": round(a[1] / a[0], 2), "ytm": round(a[2] / a[0], 2), "n": a[3],
               "amt": round(a[0] / EOK), "zero": round(a[4] / a[3] * 100, 1), "cpn_s": round(a[5] / a[3], 2), "ytm_s": round(a[6] / a[3], 2)} for (y, dim, g), a in sorted(rate_acc.items())]
# 비교용 시장금리 연평균
ry = collections.defaultdict(lambda: collections.defaultdict(list))
for r in rates:
    for k in ("ktb3", "aa3", "bbb3", "cp91"):
        if r.get(k) is not None: ry[r["d"][:4]][k].append(r[k])
mkt_year = [{"y": y, **{k: round(sum(v) / len(v), 2) for k, v in d.items()}} for y, d in sorted(ry.items())]

def tbucket(y):
    return None if y is None else "2년 이하" if y <= 2.2 else "3년" if y <= 4.2 else "5년" if y <= 6 else "7년 이상"
bacc = collections.defaultdict(lambda: collections.defaultdict(float))
for bd in bonds:
    c = bcat(bd)
    if c == "cp" or not bd.get("pay") or bd["pay"] < "2019" or bd["pay"] > TODAY: continue
    dims = {"전체": "전체", "등급": bd.get("gb"), "상품": CAT_NM[c], "만기": tbucket(bd.get("ten"))}
    for dim, g in dims.items():
      for tb in ("all", tbucket(bd.get("ten"))):
        if not g or not tb or (dim == "만기" and tb != "all"): continue
        a = bacc[(bd["pay"][:4], dim, g, tb)]
        a["n_all"] += 1
        for met in ("r", "spr", "vs_mp", "comp"):
            v = bd.get(met)
            if v is None: continue
            a[met + "_w"] += v * bd["amt"]; a[met + "_a"] += bd["amt"]; a[met + "_s"] += v; a[met + "_n"] += 1
bond_rates = []
for (y, dim, g, tb), a in sorted(bacc.items()):
    row = {"y": y, "dim": dim, "g": g, "tb": tb, "n": int(a["r_n"]), "amt": round(a["r_a"] / EOK)}
    for met in ("r", "spr", "vs_mp", "comp"):
        if a[met + "_n"]:
            row[met] = round(a[met + "_w"] / a[met + "_a"], 2 if met in ("r", "comp") else 0)
            row[met + "_s"] = round(a[met + "_s"] / a[met + "_n"], 2 if met in ("r", "comp") else 0)
            row[met + "_nn"] = int(a[met + "_n"])
    bond_rates.append(row)

# ---------------------------------------------------------------- 수요예측 월별 통계
bm = collections.defaultdict(lambda: {"n": 0, "cs": 0.0, "cw": 0.0, "iw": 0.0, "up": 0, "flat": 0, "under": 0, "ninv": 0})
for bd in bonds:
    if bcat(bd) == "cp" or not bd.get("comp") or not bd.get("pay") or bd["pay"] > TODAY: continue
    for g in ("전체", bd.get("gb")):
        if not g: continue
        a = bm[(bd["pay"][:7], g)]
        a["n"] += 1; a["cs"] += bd["comp"]; a["ninv"] += bd.get("n_bk") or 0
        if bd.get("init"): a["cw"] += bd["comp"] * bd["init"]; a["iw"] += bd["init"]
        if bd["comp"] < 1: a["under"] += 1
        elif (bd.get("up") or 1) > 1.05: a["up"] += 1
        else: a["flat"] += 1
book_m = [{"m": m, "g": g, "n": a["n"], "comp": round(a["cs"] / a["n"], 2), "comp_w": round(a["cw"] / a["iw"], 2) if a["iw"] else None,
           "up": a["up"], "flat": a["flat"], "under": a["under"], "ninv": round(a["ninv"] / a["n"], 1)} for (m, g), a in sorted(bm.items())]

def lead(b):
    u = b.get("uw") or []
    ld = [x[1] for x in u if x[0] and "대표" in x[0]]
    return ", ".join(dict.fromkeys(ld)) if ld else ""
bond_list = [{"d": b["pay"], "corp": b["corp"], "tm": b["tm"], "amt": round(b["amt"] / EOK, 1), "mat": b["mat"],
              "cat": CAT_NM[bcat(b)], "ck": bcat(b), "kind": b["kind"], "rcept": b["rcept_no"], "lead": lead(b), "n_uw": len(b.get("uw") or []),
              "grade": b.get("grade"), "r": b.get("r"), "spr": b.get("spr"), "vs_mp": b.get("vs_mp"), "ten": b.get("ten"),
              "comp": b.get("comp"), "up": b.get("up"), "init": b.get("init"), "demand": b.get("demand"), "n_bk": b.get("n_bk"), "gb": b.get("gb")}
             for b in sorted(bonds, key=lambda r: r.get("pay") or "", reverse=True) if "2019-01-01" <= (b.get("pay") or "") <= (dt.date.today() + dt.timedelta(days=45)).isoformat()]

# ---------------------------------------------------------------- 전체 채권시장 (금융위·예탁원 채권기본정보)
ksd = load("ksd_bonds.json", {})
ksd_snaps = load("ksd_snaps.json", [])
KSD_FROM = "2020-07-01"   # 스냅샷이 2020-07부터라 그 이전 발행분은 불완전
KCAT_NM = {"k_cpub": "회사채(공모)", "k_cprv": "회사채(사모)", "k_bank": "은행채", "k_card": "여전채(카드·캐피탈)", "k_fin": "기타 금융채(증권·보험·지주)",
           "k_abs": "유동화(ABS·MBS)", "k_sp": "공사채(특수채)"}
def kcat(r):
    k = r.get("kind") or ""; nm = r.get("isur") or ""
    if nm == "한국은행" or "통화안정" in (r.get("nm") or ""): return None   # 통안증권은 기업 조달이 아님
    if k == "일반회사채": return "k_cpub" if r.get("offr") == "공모" else "k_cprv"
    if k == "금융채":
        if "은행" in nm or "뱅크" in nm: return "k_bank"
        if re.search(r"카드|캐피탈|리스|파이낸|할부", nm): return "k_card"
        return "k_fin"
    if k in ("유동화SPC채", "MBS", "유동화수익증권", "유사집합투자기구채"): return "k_abs"
    if k in ("특수채", "지방공사채"): return "k_sp"
    return None
def kgrade(r):
    g = r.get("gr")
    if not g: return "무등급"
    g = collections.Counter(g).most_common(1)[0][0]
    return gbucket([g]) or "무등급"
def kdate(s): return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if s and len(s) == 8 else None
last_snap = max(ksd_snaps) if ksd_snaps else None
ksd_rows = []
for r in ksd.values():
    c = kcat(r)
    if not c or (r.get("eq") or "주식관련해당사항없음") not in ("주식관련해당사항없음", "") or not r.get("amt"): continue
    iss, exp = kdate(r.get("iss")), kdate(r.get("exp"))
    if not iss: continue
    ksd_rows.append((c, iss, exp, r))
    if iss >= KSD_FROM and iss <= TODAY:
        daily[iss][c] += r["amt"] / EOK
        daily[iss][c + "_n"] += 1
daily_rows = [{"d": d, **{k: round(v, 1) for k, v in vals.items()}} for d, vals in sorted(daily.items()) if d >= "2019-01-01"]
kwall = collections.defaultdict(lambda: collections.defaultdict(float))
live = load("ksd_live.json", {}).get("bal", {})
for c, iss, exp, r in ksd_rows:
    if exp and exp > TODAY and r["isin"] in live:   # 최신 스냅샷에 잔존하는 종목만, 잔액 기준
        kwall[exp[:7]][c] += (live[r["isin"]] if live[r["isin"]] is not None else r["amt"]) / EOK
ksd_wall = [{"m": k, **{a: round(b_, 1) for a, b_ in v.items()}} for k, v in sorted(kwall.items())]
# 금리 추이(표면이율 · 국고 대비)
kacc = collections.defaultdict(lambda: collections.defaultdict(float))
for c, iss, exp, r in ksd_rows:
    if iss < KSD_FROM or iss > TODAY or r.get("cpn") is None or not (0 < r["cpn"] < 25) or not exp: continue
    try: ten = (dt.date.fromisoformat(exp) - dt.date.fromisoformat(iss)).days / 365.25
    except ValueError: continue
    if ten < 0.9: continue  # 1년 미만 단기물 제외(금리 성격이 다름)
    k = ktb_on(iss, ten); spr = (r["cpn"] - k) * 100 if k is not None else None
    dims = {"전체": "전체", "종류": KCAT_NM[c], "등급": kgrade(r), "만기": tbucket(ten),
            "공모/사모": "공모" if r.get("offr") == "공모" else "사모"}
    for dim, g in dims.items():
      for tb in ("all", tbucket(ten)):
        if not g or not tb or (dim == "만기" and tb != "all"): continue
        a = kacc[(iss[:4], dim, g, tb)]
        for met, v in (("r", r["cpn"]), ("spr", spr)):
            if v is None: continue
            a[met + "_w"] += v * r["amt"]; a[met + "_a"] += r["amt"]; a[met + "_s"] += v; a[met + "_n"] += 1
ksd_rates = []
for (y, dim, g, tb), a in sorted(kacc.items()):
    row = {"y": y, "dim": dim, "g": g, "tb": tb, "n": int(a["r_n"]), "amt": round(a["r_a"] / EOK)}
    for met in ("r", "spr"):
        if a[met + "_n"]:
            row[met] = round(a[met + "_w"] / a[met + "_a"], 2 if met == "r" else 0)
            row[met + "_s"] = round(a[met + "_s"] / a[met + "_n"], 2 if met == "r" else 0)
            row[met + "_nn"] = int(a[met + "_n"])
    ksd_rates.append(row)
# 드릴다운용 목록(별도 파일)
ksd_list = sorted([{"d": iss, "isur": r.get("isur"), "nm": r.get("nm"), "ck": c, "cat": KCAT_NM[c], "offr": r.get("offr"),
                    "amt": round(r["amt"] / EOK, 1), "cpn": r.get("cpn"), "gr": kgrade(r) if r.get("gr") else None,
                    "g1": (r.get("gr") or [None])[0], "mat": exp, "rank": r.get("rank")}
                   for c, iss, exp, r in ksd_rows if iss >= "2020-01-01"], key=lambda x: x["d"], reverse=True)
json.dump(ksd_list, open(os.path.join(OUT, "ksd_list.json"), "w"), ensure_ascii=False, separators=(",", ":"))

def league(rows, since):
    acc = collections.defaultdict(lambda: [0.0, 0])
    for name, amt, d in rows:
        if d and d >= since and name: acc[name][0] += amt; acc[name][1] += 1
    return [{"n": k, "amt": round(v[0] / EOK), "cnt": v[1]} for k, v in sorted(acc.items(), key=lambda kv: -kv[1][0])[:15]]
y1 = (dt.date.today() - dt.timedelta(days=365)).isoformat()
uw_rows = []
for b in bonds:
    if bcat(b) == "cp": continue
    for sen, nm, amt in b.get("uw") or []:
        if nm and nm != "-" and amt: uw_rows.append((re.sub(r"\(주\)|주식회사|㈜", "", nm).strip(), amt, b.get("pay")))
inv_rows = []
for m in mezz:
    for a in m.get("allot") or []:
        if a.get("amt"): inv_rows.append((inv_name(a["name"]), a["amt"], m.get("pay") or m.get("board")))
leagues = {"bond_uw": league(uw_rows, y1), "mezz_inv": league(inv_rows, y1)}

# ---------------------------------------------------------------- 만기·풋 도래 기업 유동성 점검 (duelib + dart_health)
import duelib
health = load("health.json", {}) or {}
ccodes = load("corp_codes.json", {}) or {}
by_code = ccodes.get("by_code", {})
by_name = duelib.Names(ccodes.get("by_name", {}), by_code)
import grades
_live = load("ksd_live.json", {}) or {}
_kb = ksd or {}
CGR = grades.build(dt.date.today(), bonds, _kb.values(), _live.get("bal", {}), _live.get("bas", "0"), by_name)   # 키 → [등급, 기준일, 현재 여부]
def cgr_of(code, nm): return CGR.get(code or by_name.get(duelib.norm(nm)) or "N:" + duelib.norm(nm))
grade_by_code = {k: v[0] for k, v in CGR.items() if v[2]}
cls_by_code = {m["corp_code"]: m.get("cls") for m in mezz}
m6 = (dt.date.today() - dt.timedelta(days=183)).isoformat()
refi6 = collections.defaultdict(lambda: [0, 0.0])
for m in mezz:
    d = m.get("board") or ""
    use = m.get("use") or {}
    if d >= m6 and m.get("amt") and use.get("채무상환", 0) > 0:
        refi6[m["corp_code"]][0] += 1; refi6[m["corp_code"]][1] += use["채무상환"] / EOK
obs, DUE_S, DUE_E = duelib.obligations(dt.date.today(), 3)
due_grp = {}
for o in obs:
    code = o["corp_code"] or by_name.get(duelib.norm(o["corp"]))
    k = code or o["key"]
    g = due_grp.get(k)
    if not g:
        nm = by_code.get(code, [o["corp"]])[0] if code else o["corp"]
        sc = by_code.get(code, [None, ""])[1] if code else ""
        cl = cls_by_code.get(code) or o.get("cls")
        mk = LISTED.get(cl) if cl else ("상장" if sc else "비상장")
        g = due_grp[k] = {"code": code, "corp": nm, "mk": mk, "fin": o["fin"], "grade": grade_by_code.get(k), "items": []}
    it = {x: o.get(x) for x in ("d", "ev", "prod", "amt", "basis", "offr", "exact", "rcept", "px", "floor", "mat")}
    it["tm"] = o.get("tm") if o["prod"] in ("CB", "BW", "EB") else (o.get("tm") or "")
    if o.get("grade"): it["gr"] = o["grade"]
    if o["prod"] in ("CB", "BW", "EB") and o.get("px"):
        cur = PX.get(pnorm(o["corp"]))
        if cur: it["cur"] = cur[1]
    g["items"].append(it)
due_cos = []
for k, g in due_grp.items():
    h = health.get(g["code"] or "", {})
    f = h.get("fin")
    if f:
        f = {a: (round(v / EOK, 1) if isinstance(v, (int, float)) else v) for a, v in f.items()}
    evs = [dict(e, lvl="amber") if re.search(r"해제|해소|철회|취하|기각|취소", e["nm"]) else e for e in h.get("ev", [])]   # 해제·철회류는 주의로 낮춤
    g.update({"f": f, "ev": evs, "h_asof": h.get("asof"), "refi": refi6.get(g["code"]) if g["code"] else None})
    g["items"].sort(key=lambda x: x["d"])
    due_cos.append(g)
due_cos.sort(key=lambda g: -sum(i["amt"] for i in g["items"]))
# ---------------------------------------------------------------- 니치 레이더·선제 접촉 리스트
import niche
def rates_on(d, ten):   # ten=None 이면 회사채 AA- 3년, 아니면 비슷한 만기 국고
    if ten is not None: return ktb_on(d, ten)
    i = bisect.bisect_right(_rd, d) - 1
    return rate_by_d[_rd[i]].get("aa3") if i >= 0 else None
niche_out = niche.build(dt.date.today(), bonds, bcat, mezz, [(iss, exp, r) for c, iss, exp, r in ksd_rows if c == "k_cprv"], rates_on,
                        health, by_name, by_code, grade_by_code, cls_by_code, LISTED, PX, pnorm, load("industry.json", {}))
due = {"from": DUE_S, "to": DUE_E, "cos": due_cos, "n_health": sum(1 for g in due_cos if g.get("h_asof"))}

cgr = {}
for nm, code in [(c["corp"], c["code"]) for c in niche_out["contacts"]] + [(c["corp"], c["code"]) for c in due_cos] + [(x["corp"], None) for x in niche_out["prv"]] \
        + [(x["corp"], x["corp_code"]) for x in mezz + bonds if (x.get("pay") or x.get("board") or "") > (dt.date.today() - dt.timedelta(days=370)).isoformat()]:
    e = cgr_of(code, nm)
    if e: cgr[nm] = e
out = {"asof": TODAY, "cgr": cgr, "niche": niche_out, "due": due, "daily": daily_rows, "wall": wall_rows, "overhang": over_rows, "put": put_rows, "over_deals": over_deals, "price_asof": price_asof, "leagues": leagues,
       "rates": [{k: r[k] for k in ("d", "ktb3", "aa3", "bbb3", "cp91", "base") if k in r} for r in rates],
       "ecos_q": ecos_q, "deals": deals, "mezz_rates": mezz_rates, "bond_rates": bond_rates, "ksd_rates": ksd_rates, "book_m": book_m, "ksd_wall": ksd_wall,
       "ksd_meta": {"from": KSD_FROM, "last_snap": last_snap, "n": len(ksd_rows)}, "mkt_year": mkt_year, "bonds": bond_list,
       "coverage": {"bond_first": min((b["pay"] for b in bonds if b.get("pay")), default=None),
                    "mezz_first": min((x for x in (m.get("pay") or m.get("board") for m in mezz) if x and x >= "2019"), default=None),
                    "n_bond": len(bonds), "n_mezz": len(mezz)}}
json.dump(out, open(os.path.join(OUT, "data.json"), "w"), ensure_ascii=False, separators=(",", ":"))
print("built", {k: len(v) if isinstance(v, list) else v for k, v in out.items() if k not in ("coverage", "due")}, out["coverage"])
