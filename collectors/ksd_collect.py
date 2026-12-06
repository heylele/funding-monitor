"""금융위원회·한국예탁결제원 채권기본정보(공공데이터포털) → 사모채·금융채·ABS·특수채까지 포함한 '전체 채권시장'

원리: getBondBasiInfo_V2 는 기준일(basDt)에 '잔존'하는 모든 채권 목록(약 2.5~3만 종목)을 준다.
      월말 스냅샷을 2019년부터 모아 ISIN 기준으로 합치면 발행 이력(발행일·금액·공모/사모·등급·표면금리)과
      만기벽을 얻는다. 매일 실행 때는 최신 스냅샷 하나만 추가로 합친다.
키: 환경변수 DATA_GO_KR_KEY (공공데이터포털 일반 인증키) · 이용허락 공공누리 2유형(비상업)
출력: data/raw/ksd_bonds.json (ISIN → 축약 레코드), data/raw/ksd_snaps.json (처리한 기준일)
사용: python collectors/ksd_collect.py            # 최근 영업일 스냅샷 1개
      python collectors/ksd_collect.py backfill   # 2019-01부터 월말 스냅샷 전부(이미 한 달은 건너뜀)
"""
import datetime as dt, json, os, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
URL = "https://apis.data.go.kr/1160100/GetBondIssuInfoService_V2/getBondBasiInfo_V2"
ROWS = 5000
# 정부·지자체 채권은 기업 자금조달이 아니므로 제외
SKIP_KIND = {"국채", "지방채", "SLBS", "통안증권"}


def get(bas, page):
    q = urllib.parse.urlencode({"serviceKey": KEY, "resultType": "json", "numOfRows": ROWS, "pageNo": page, "basDt": bas})
    for i in range(5):
        try:
            with urllib.request.urlopen(f"{URL}?{q}", timeout=150) as r:
                body = json.loads(r.read().decode("utf-8"))["response"]["body"]
            it = body["items"]["item"] if isinstance(body.get("items"), dict) else []
            return int(body.get("totalCount", 0)), it if isinstance(it, list) else [it]
        except Exception:
            time.sleep(5 * (i + 1))
    return None, []


def slim(r):
    g = [r.get(k) for k in ("kisScrsItmsKcdNm", "kbpScrsItmsKcdNm", "niceScrsItmsKcdNm", "fnScrsItmsKcdNm")]
    num = lambda x: float(x) if x not in (None, "") else None
    return {"isin": r["isinCd"], "nm": r.get("isinCdNm"), "isur": r.get("bondIsurNm"),
            "kind": r.get("scrsItmsKcdNm"), "offr": r.get("bondOffrMcdNm"), "rank": r.get("bondRnknDcdNm"),
            "eq": r.get("pclrBondKcdNm"), "iss": r.get("bondIssuDt"), "exp": r.get("bondExprDt"),
            "amt": num(r.get("bondIssuAmt")), "_bal": num(r.get("bondBal")), "cpn": num(r.get("bondSrfcInrt")), "cur": r.get("bondIssuCurCd"),
            "gr": [x for x in g if x] or None}


def snapshot(bas):
    total, first, use = None, [], bas
    d0 = dt.datetime.strptime(bas, "%Y%m%d").date()
    for back in range(0, 6):  # 공휴일이면 직전 영업일로
        d = d0 - dt.timedelta(days=back)
        if d.weekday() >= 5: continue
        use = d.strftime("%Y%m%d"); total, first = get(use, 1)
        if total: break
    if not total: return bas, None
    bas_q = use
    rows = list(first)
    pages = (total + ROWS - 1) // ROWS
    for p in range(2, pages + 1):
        _, it = get(bas_q, p)
        rows += it
    if len(rows) < total * 0.98: return bas, None  # 덜 받은 스냅샷은 버리고 다음에 다시
    return bas, [slim(r) for r in rows if r.get("scrsItmsKcdNm") not in SKIP_KIND and r.get("bondIssuCurCd", "KRW") == "KRW"]


def month_ends(start="2020-06"):  # 공공데이터포털 이력은 2020-06 말부터
    y, m = map(int, start.split("-")); out = []
    today = dt.date.today()
    while (y, m) < (today.year, today.month):
        nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
        d = nxt - dt.timedelta(days=1)
        while d.weekday() >= 5: d -= dt.timedelta(days=1)  # 월말 영업일(주말만 보정)
        out.append(d.strftime("%Y%m%d")); y, m = nxt.year, nxt.month
    return out


def latest_bdays(n=4):
    d, out = dt.date.today() - dt.timedelta(days=1), []
    while len(out) < n:
        if d.weekday() < 5: out.append(d.strftime("%Y%m%d"))
        d -= dt.timedelta(days=1)
    return out


if __name__ == "__main__":
    if not KEY:
        print("[ksd] DATA_GO_KR_KEY 없음 → 건너뜀"); sys.exit(0)
    bpath, spath = os.path.join(RAW, "ksd_bonds.json"), os.path.join(RAW, "ksd_snaps.json")
    bonds = json.load(open(bpath)) if os.path.exists(bpath) else {}
    snaps = set(json.load(open(spath))) if os.path.exists(spath) else set()
    if len(sys.argv) > 1 and sys.argv[1] == "backfill":
        todo = [d for d in month_ends() if d not in snaps]
    else:
        todo = []
        for d in latest_bdays():  # 공휴일이면 빈 응답 → 직전 영업일로
            _, it = get(d, 1)
            if it: todo = [d]; break
    print("[ksd] 스냅샷", len(todo), todo[:3], flush=True)
    with ThreadPoolExecutor(4) as ex:
        for bas, rows in ex.map(snapshot, todo):
            if rows is None:
                print("[ksd] 실패(다음에 재시도)", bas, flush=True); continue
            new = 0
            if bas >= max(snaps | {bas}):
                json.dump({"bas": bas, "bal": {r["isin"]: r["_bal"] for r in rows}}, open(os.path.join(RAW, "ksd_live.json"), "w"), separators=(",", ":"))
            for r in rows:
                r.pop("_bal", None)
                if r["isin"] not in bonds: new += 1
                bonds[r["isin"]] = {**bonds.get(r["isin"], {}), **{k: v for k, v in r.items() if v not in (None, "")}}
            snaps.add(bas)
            print(f"[ksd] {bas} 종목 {len(rows)} 신규 {new} 누적 {len(bonds)}", flush=True)
            json.dump(bonds, open(bpath, "w"), ensure_ascii=False, separators=(",", ":"))
            json.dump(sorted(snaps), open(spath, "w"))
