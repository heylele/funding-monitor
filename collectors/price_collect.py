"""상장 종목 종가 (금융위원회_주식시세정보, 공공데이터포털) → 메자닌 전환가 대비 현재 주가 비교용
필요: 공공데이터포털에서 '금융위원회_주식시세정보' 활용신청 (같은 DATA_GO_KR_KEY 사용)
출력: data/raw/prices.json  {"asof": YYYYMMDD, "px": {정규화한 종목명: [단축코드, 종가, 시장]}}
"""
import datetime as dt, json, os, re, sys, time, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
URL = "https://apis.data.go.kr/1160100/service/GetStockSecuritiesInfoService/getStockPriceInfo"


def norm(s):
    s = re.sub(r"\(주\)|㈜|주식회사|\s", "", s or "")
    return s.upper()


def get(bas):
    q = urllib.parse.urlencode({"serviceKey": KEY, "resultType": "json", "numOfRows": 5000, "pageNo": 1, "basDt": bas})
    for i in range(4):
        try:
            with urllib.request.urlopen(f"{URL}?{q}", timeout=90) as r:
                raw = r.read().decode("utf-8")
            if "SERVICE_KEY_IS_NOT_REGISTERED" in raw:
                print("[price] 주식시세정보 API 활용신청이 필요합니다 (공공데이터포털)"); return None
            body = json.loads(raw)["response"]["body"]
            it = body["items"]["item"] if isinstance(body.get("items"), dict) else []
            return it if isinstance(it, list) else [it]
        except Exception:
            time.sleep(4 * (i + 1))
    return []


if __name__ == "__main__":
    if not KEY:
        print("[price] DATA_GO_KR_KEY 없음 → 건너뜀"); sys.exit(0)
    d = dt.date.today()
    for _ in range(10):  # 시세는 다음 영업일 오후에 반영 → 최근 영업일부터 거슬러 올라가며 시도
        d -= dt.timedelta(days=1)
        if d.weekday() >= 5: continue
        rows = get(d.strftime("%Y%m%d"))
        if rows is None: sys.exit(0)
        if rows:
            px = {norm(r["itmsNm"]): [r.get("srtnCd"), float(r["clpr"]), r.get("mrktCtg")] for r in rows if r.get("clpr")}
            json.dump({"asof": d.strftime("%Y%m%d"), "px": px}, open(os.path.join(RAW, "prices.json"), "w"), ensure_ascii=False)
            print("[price]", d, len(px)); break
