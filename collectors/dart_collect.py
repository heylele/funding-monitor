"""DART 수집기: 메자닌(CB·BW·EB 발행결정) + 공모 회사채(증권신고서 채무증권)

사용: python collectors/dart_collect.py --start 20190101 [--end YYYYMMDD]
키: 환경변수 DART_API_KEY 또는 ~/.config/dart/key
출력: data/raw/mezz.json, data/raw/bonds.json (증분 갱신)
"""
import argparse, datetime as dt, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
import urllib.request, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
os.makedirs(RAW, exist_ok=True)
BASE = "https://opendart.fss.or.kr/api/"


def key():
    k = os.environ.get("DART_API_KEY")
    if not k:
        k = open(os.path.expanduser("~/.config/dart/key")).read()
    return k.strip()


KEY = key()


def call(ep, **p):
    p["crtfc_key"] = KEY
    url = BASE + ep + "?" + urllib.parse.urlencode(p)
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                d = json.loads(r.read().decode("utf-8"))
            if d.get("status") == "020":  # 요청 제한 초과
                time.sleep(5); continue
            return d
        except Exception as e:  # 네트워크 일시 오류 재시도
            time.sleep(2 * (i + 1))
    return {"status": "err"}


def month_windows(start, end):
    s = dt.datetime.strptime(start, "%Y%m%d").date()
    e = dt.datetime.strptime(end, "%Y%m%d").date()
    while s <= e:
        nxt = (s.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        yield s.strftime("%Y%m%d"), min(e, nxt - dt.timedelta(days=1)).strftime("%Y%m%d")
        s = nxt


def list_filings(detail_ty, start, end, keep):
    """list.json 을 월 단위로 훑어 keep(report_nm) 이 참인 공시만 반환"""
    out = []
    wins = list(month_windows(start, end))

    def one(w):
        res, page = [], 1
        while True:
            d = call("list.json", bgn_de=w[0], end_de=w[1], pblntf_detail_ty=detail_ty,
                     page_count=100, page_no=page)
            if d.get("status") != "000":
                break
            res += [x for x in d["list"] if keep(x["report_nm"])]
            if page >= d["total_page"]:
                break
            page += 1
        return res

    with ThreadPoolExecutor(8) as ex:
        for r in ex.map(one, wins):
            out += r
    return out


# ---------------------------------------------------------------- 메자닌
MEZZ = {"CB": ("전환사채권발행결정", "cvbdIsDecsn.json"),
        "BW": ("신주인수권부사채권발행결정", "bdwtIsDecsn.json"),
        "EB": ("교환사채권발행결정", "exbdIsDecsn.json")}


def num(s):
    if s is None: return None
    s = str(s).replace(",", "").strip()
    try: return float(s)
    except ValueError: return None


def ymd(s):
    m = re.search(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})", s or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def norm_mezz(t, x):
    g = x.get
    fd = {k: num(g(f)) or 0 for k, f in [("시설", "fdpp_fclt"), ("영업양수", "fdpp_bsninh"), ("운영", "fdpp_op"),
                                       ("채무상환", "fdpp_dtrp"), ("타법인증권", "fdpp_ocsa"), ("기타", "fdpp_etc")]}
    if t == "EB":
        px, lw, ratio = g("ex_prc"), g("act_mktprcfl_cvprc_lwtrsprc") or "-", g("tisstk_vs") or g("extg_tisstk_vs")
        target = g("extg")
    elif t == "BW":
        px, lw, ratio = g("ex_prc"), g("act_mktprcfl_cvprc_lwtrsprc"), g("nstk_isstk_tisstk_vs")
        target = g("nstk_isstk_knd")
    else:
        px, lw, ratio = g("cv_prc"), g("act_mktprcfl_cvprc_lwtrsprc"), g("cvisstk_tisstk_vs")
        target = g("cvisstk_knd")
    return {
        "rcept_no": g("rcept_no"), "type": t, "corp_code": g("corp_code"), "corp": g("corp_name"),
        "cls": g("corp_cls"), "tm": g("bd_tm"), "kind": g("bd_knd"),
        "amt": num(g("bd_fta")), "ovs_amt": num(g("ovis_fta")), "ovs_cur": g("ovis_fta_crn"),
        "cpn": num(g("bd_intr_ex")), "ytm": num(g("bd_intr_sf")),
        "mat": ymd(g("bd_mtd")), "board": ymd(g("bddd")), "pay": ymd(g("pymd")) or ymd(g("sbd")),
        "method": g("bdis_mthn"), "px": num(px), "floor": num(lw), "floor_basis": g("act_mktprcfl_cvprc_lwtrsprc_bs"),
        "lt70": g("rmislmt_lt70p"), "ratio": num(ratio), "target": target,
        "conv_from": ymd(g("cvrqpd_bgd") or g("expd_bgd") or g("exrqpd_bgd")), "rep": g("rpmcmp"), "guar": g("grint"),
        "bw_split": g("bdwt_div_atn"), "bw_pay": g("nstk_pym_mth"), "px_method": (g("ex_prc_dmth") or g("cv_prc_dmth") or "")[:200],
        "use": fd, "note": (g("ex_sm_r") or "")[:300],
    }


def collect_mezz(start, end):
    filings = list_filings("B001", start, end, lambda n: any(v[0] in n for v in MEZZ.values()))
    pairs = sorted({(x["corp_code"], t) for x in filings for t, v in MEZZ.items() if v[0] in x["report_nm"]})
    print(f"[mezz] 공시 {len(filings)}건, 발행사x유형 {len(pairs)}", flush=True)

    def detail(p):
        c, t = p
        wide = (dt.datetime.strptime(start, "%Y%m%d") - dt.timedelta(days=730)).strftime("%Y%m%d")
        d = call(MEZZ[t][1], corp_code=c, bgn_de=wide, end_de=end)
        return [norm_mezz(t, x) for x in d.get("list", [])] if d.get("status") == "000" else []

    rows = []
    with ThreadPoolExecutor(6) as ex:
        for r in ex.map(detail, pairs):
            rows += r
    # 정정 공시 → 같은 회사·유형·회차는 마지막 접수본만
    best = {}
    for r in rows:
        k = (r["corp_code"], r["type"], r["tm"], r["board"] if not r["tm"] else "")
        if k not in best or r["rcept_no"] > best[k]["rcept_no"]:
            best[k] = r
    return list(best.values())


# ---------------------------------------------------------------- 공모 회사채
FIN_PAT = re.compile(r"(신한지주|뱅크|해상|코리안리|재보험|주택도시보증공사|은행|캐피탈|카드|증권|금융|투자|리스|생명|화재|손해보험|보험|저축|자산운용|파이낸|부동산투자회사|리츠|에이엠씨|대부)")


def collect_bonds(start, end, reuse=False):
    if reuse:  # 이미 수집된 발행사로 상세만 다시 받기 (필드 추가 시)
        old = json.load(open(os.path.join(RAW, "bonds.json")))
        corps, filings = sorted({x["corp_code"] for x in old}), old
    else:
        filings = list_filings("C002", start, end, lambda n: "증권신고서(채무증권)" in n)
        corps = sorted({x["corp_code"] for x in filings})
    print(f"[bond] 공시 {len(filings)}건, 발행사 {len(corps)}", flush=True)

    def detail(c):
        wide = (dt.datetime.strptime(start, "%Y%m%d") - dt.timedelta(days=60)).strftime("%Y%m%d")
        d = call("bdRs.json", corp_code=c, bgn_de=wide, end_de=end)
        out, uw = [], {}
        groups = d.get("group", []) if d.get("status") == "000" else []
        for g in groups:  # 인수인정보: (접수번호, 회차) → [(대표/인수, 회사, 인수금액)]
            if g.get("title") == "인수인정보":
                for x in g["list"]:
                    uw.setdefault((x["rcept_no"], x.get("tm")), []).append([x.get("actsen"), x.get("actnmn"), num(x.get("udtamt"))])
        for g in groups:
            if g.get("title") != "일반사항": continue
            for x in g["list"]:
                out.append({"rcept_no": x["rcept_no"], "corp_code": x["corp_code"], "corp": x["corp_name"],
                            "cls": x["corp_cls"], "tm": x["tm"], "kind": x["bdnmn"], "method": x["slmth"],
                            "amt": num(x["fta"]), "pay": ymd(x["pymd"]), "mat": ymd(x["rpd"]),
                            "rate": x.get("intr"), "fin": bool(FIN_PAT.search(x["corp_name"])),
                            "uw": uw.get((x["rcept_no"], x["tm"]), [])})
        return out

    rows = []
    with ThreadPoolExecutor(6) as ex:
        for r in ex.map(detail, corps):
            rows += r
    best = {}
    for r in rows:  # 같은 회차(트랜치)는 최종 접수본
        k = (r["corp_code"], r["tm"])
        if k not in best or r["rcept_no"] > best[k]["rcept_no"]:
            best[k] = r
    return [r for r in best.values() if r["amt"]]


def merge(path, new, keyf):
    old = json.load(open(path)) if os.path.exists(path) else []
    m = {keyf(r): r for r in old}
    for r in new:
        m[keyf(r)] = r
    json.dump(sorted(m.values(), key=lambda r: r.get("pay") or ""), open(path, "w"), ensure_ascii=False)
    return len(m)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=(dt.date.today() - dt.timedelta(days=45)).strftime("%Y%m%d"))
    ap.add_argument("--end", default=dt.date.today().strftime("%Y%m%d"))
    ap.add_argument("--only", choices=["mezz", "bond"])
    ap.add_argument("--reuse", action="store_true", help="공모채 발행사 목록을 기존 파일에서 재사용")
    a = ap.parse_args()
    if a.only != "bond":
        n = merge(os.path.join(RAW, "mezz.json"), collect_mezz(a.start, a.end),
                  lambda r: (r["corp_code"], r["type"], r["tm"] or r["board"]))
        print("[mezz] 누적", n)
    if a.only != "mezz":
        n = merge(os.path.join(RAW, "bonds.json"), collect_bonds(a.start, a.end, a.reuse), lambda r: (r["corp_code"], r["tm"]))
        print("[bond] 누적", n)
