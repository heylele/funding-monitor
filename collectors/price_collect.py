"""상장 종목 종가 (금융위원회_주식시세정보, 공공데이터포털) → 메자닌 전환가 대비 현재 주가 비교용
필요: 공공데이터포털에서 '금융위원회_주식시세정보' 활용신청 (같은 DATA_GO_KR_KEY 사용)
출력: data/raw/prices.json  {"asof": YYYYMMDD, "px": {정규화한 종목명: [단축코드, 종가, 시장, 시가총액(억)]}}
주의: 2026년에 주소가 _V2 로 바뀌었다. 예전 주소는 NO_OPENAPI_SERVICE_ERROR 를 준다
"""
import datetime as dt, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
URL = "https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2"


def norm(s):
    s = re.sub(r"\(주\)|㈜|주식회사|\s", "", s or "")
    return s.upper()


def page(bas, no, rows=1000):
    """한 페이지. 서버가 연결을 자주 끊어서 여러 번 재시도한다. 반환 (전체 건수, 목록) 또는 None(끝내 실패)"""
    q = urllib.parse.urlencode({"serviceKey": KEY, "resultType": "json", "numOfRows": rows, "pageNo": no, "basDt": bas})
    err = None
    for i in range(8):
        try:
            with urllib.request.urlopen(f"{URL}?{q}", timeout=90) as r:
                raw = r.read().decode("utf-8")
            if "OpenAPI_ServiceResponse" in raw:
                m = re.search(r'returnAuthMsg"?[>:\s"]+([^"<]+)', raw)
                err = m.group(1) if m else raw[:120]
            else:
                body = json.loads(raw)["response"]["body"]
                it = body["items"]["item"] if isinstance(body.get("items"), dict) else []
                return int(body.get("totalCount") or 0), (it if isinstance(it, list) else [it])
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code} " + e.read().decode("utf-8", "ignore")[:160].replace("\n", " ")
        except Exception as e:
            err = str(e)
        time.sleep(min(3 * (i + 1), 15))
    print(f"[price] {bas} {no}쪽 실패: {err}", flush=True)
    return None


def get(bas):
    """그날 전 종목. 휴장일이면 [], 호출 실패면 None"""
    first = page(bas, 1)
    if first is None: return None
    total, rows = first
    for no in range(2, (total + 999) // 1000 + 1):
        nx = page(bas, no)
        if nx is None: return None
        rows = rows + nx[1]
    return rows if len(rows) >= total * 0.98 else None


if __name__ == "__main__":
    if not KEY:
        print("[price] DATA_GO_KR_KEY 없음 → 건너뜀"); sys.exit(0)
    d, fails = dt.date.today(), 0
    for _ in range(12):  # 시세는 다음 영업일 오후에 반영 → 최근 영업일부터 거슬러 올라가며 시도
        d -= dt.timedelta(days=1)
        if d.weekday() >= 5: continue
        rows = get(d.strftime("%Y%m%d"))
        if rows is None:
            fails += 1
            if fails >= 3: print("[price] 연속 실패 → 기존 주가 유지"); break
            continue
        if rows:
            px = {norm(r["itmsNm"]): [r.get("srtnCd"), float(r["clpr"]), r.get("mrktCtg"), round(float(r.get("mrktTotAmt") or 0) / 1e8)]
                  for r in rows if r.get("clpr")}
            json.dump({"asof": d.strftime("%Y%m%d"), "px": px}, open(os.path.join(RAW, "prices.json"), "w"), ensure_ascii=False)
            print("[price]", d, len(px)); break
