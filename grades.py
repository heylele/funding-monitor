"""회사 등급표: 무보증 선순위 회사채 등급만 사용 (보증사채·후순위·신종·CP 제외)
현재 = 예탁원 최신 스냅샷에 남아 있는 등급 회사채의 최빈 등급, 없으면 최근 12개월 DART 공모채 발행 등급
과거 = 등급을 받았던 마지막 회사채의 등급과 그 시점 → 화면에 연월과 함께 회색으로만 표시, 조건·위험 판정에는 쓰지 않음"""
import collections, datetime as dt, re
import duelib

# 은행 보증 등으로 AAA를 받은 채권은 회사 등급이 아니다. 자체 AAA로 확인되는 곳(발전 공기업·통신·현대차·기아·KT&G)이거나 마지막 AAA 아닌 등급이 AA+ 인 곳만 AAA로 본다
AAA_OK = re.compile(r"^(한국.*(발전|수력원자력|전력|공사)|SK텔레콤|케이티|케이티앤지|현대자동차|기아|.*금융지주|KB금융)$")
OK = re.compile(r"^(AAA|AA|A|BBB|BB|B|CCC|CC|C|D)[+-]?$")


def norm_g(g):
    g = re.sub(r"0$", "", (g or "").strip())
    return g if OK.match(g) else None


def build(today, bonds, ksd, live, bas, by_name):
    key = lambda nm: by_name.get(duelib.norm(nm)) or "N:" + duelib.norm(nm)
    rows = collections.defaultdict(list)
    for r in ksd:
        if r.get("kind") != "일반회사채" or r.get("rank") != "선순위" or not r.get("gr") or "신종" in (r.get("nm") or ""): continue
        g, k = norm_g(duelib.grade_of(r["gr"])), key(r["isur"])
        if not g: continue
        out = r["isin"] in live and (live[r["isin"]] is None or live[r["isin"]] > 0) and (r.get("exp") or "9") > bas
        rows[k].append((out, min(r.get("exp") or bas, bas), r["iss"], g, r["isur"]))
    res, y1 = {}, (today - dt.timedelta(days=365)).isoformat()
    for k, L in rows.items():
        nx = [x for x in L if x[3] != "AAA"]
        if not AAA_OK.match(L[0][4]) and not (nx and max(nx, key=lambda x: x[2])[3] == "AA+"): L = [x for x in L if x[3] != "AAA"]
        if not L: continue
        cur = [x for x in L if x[0]]
        if cur:
            c = collections.Counter(x[3] for x in cur); top = max(c.values())
            res[k] = [next(x[3] for x in sorted(cur, key=lambda x: x[2], reverse=True) if c[x[3]] == top), duelib.kdate(bas), 1]
        else:
            x = max(L, key=lambda x: (x[1], x[2])); res[k] = [x[3], duelib.kdate(x[1]), 0]
    for b in sorted(bonds, key=lambda b: b.get("pay") or ""):
        g, k = norm_g(b.get("grade")), b["corp_code"]
        if not g or not b.get("pay") or b["pay"] > today.isoformat() or b.get("kind") not in ("무보증사채", "담보부사채") or b["kind"] == "담보부사채": continue
        if g == "AAA" and not AAA_OK.match(b["corp"]): continue
        e = res.get(k)
        if e and (e[2] or e[1] >= b["pay"]): continue
        res[k] = [g, b["pay"], int(b["pay"] >= y1)]
    return res
