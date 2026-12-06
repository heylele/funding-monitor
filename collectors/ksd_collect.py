"""금융위원회·한국예탁결제원(공공데이터포털) 수집기 — 사모채·금융채·ABS까지 포함한 '전체 채권시장' 발행/만기

필요: 공공데이터포털에서 아래 2개 API 활용신청 후 인증키(Decoding 키)를 DATA_GO_KR_KEY 로 등록
  - 금융위원회_채권발행정보 (15043421) : 종류별 발행·만기 현황 → 일별 신규발행·상환 총량
  - 금융위원회_채권기본정보 (15059592) : 종목별 발행일·만기일·발행금액 → 만기벽(사모 포함)
이용허락: 공공누리 제2유형(출처표시+상업적 이용금지) → 개인 모니터링 용도로만 사용

오퍼레이션명은 포털 명세 개편 시 바뀌는 일이 있어, 첫 실행 때 후보를 차례로 호출해
정상 응답을 주는 것을 data/raw/ksd_ops.json 에 기록하고 이후에는 그것을 쓴다.
"""
import datetime as dt, json, os, sys, time, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
BASE = "https://apis.data.go.kr/1160100/service/"

CANDIDATES = {
    "kind_stat": [("GetBondTradInfoService_V2", "getIssuIssuItemStat_V2"), ("GetBondIssuInfoService", "getIssuIssuItemStat"),
                  ("GetBondTradInfoService_V2", "getBondIssuInfoByKind_V2"), ("GetBondIssuInfoService_V2", "getIssuIssuItemStat_V2")],
    "bond_basic": [("GetBondIssuInfoService_V2", "getBondBasiInfo_V2"), ("GetBondIssuInfoService", "getBondBasiInfo"),
                   ("GetBondIssuInfoService_V2", "getBondBasiInfoV2")],
}


def get(svc, op, **p):
    p.update(serviceKey=KEY, resultType="json")
    url = f"{BASE}{svc}/{op}?" + urllib.parse.urlencode(p)
    for i in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            err = e; time.sleep(3)
    raise err


def items(d):
    it = d.get("response", {}).get("body", {}).get("items", {})
    it = it.get("item", []) if isinstance(it, dict) else it
    return it if isinstance(it, list) else [it]


def resolve():
    path = os.path.join(RAW, "ksd_ops.json")
    ops = json.load(open(path)) if os.path.exists(path) else {}
    probe = (dt.date.today() - dt.timedelta(days=7)).strftime("%Y%m%d")
    for name, cands in CANDIDATES.items():
        if name in ops: continue
        for svc, op in cands:
            try:
                d = get(svc, op, pageNo=1, numOfRows=5, basDt=probe)
                if d.get("response", {}).get("header", {}).get("resultCode") == "00":
                    ops[name] = [svc, op]; print("[ksd] 사용 오퍼레이션", name, svc, op, "필드:", list((items(d) or [{}])[0].keys())); break
            except Exception as e:
                print("[ksd] 후보 실패", svc, op, e)
    json.dump(ops, open(path, "w"))
    return ops


def kind_stat(ops, days=45):
    """일자별 종류별 신규발행/상환/증감 → data/raw/ksd_daily.json (증분)"""
    svc, op = ops["kind_stat"]
    path = os.path.join(RAW, "ksd_daily.json")
    hist = json.load(open(path)) if os.path.exists(path) else []
    have = {(r.get("basDt"), r.get("scrsItmsKcdNm")) for r in hist}
    for k in range(days):
        d = (dt.date.today() - dt.timedelta(days=k)).strftime("%Y%m%d")
        for r in items(get(svc, op, pageNo=1, numOfRows=500, basDt=d)):
            if r and (r.get("basDt"), r.get("scrsItmsKcdNm")) not in have:
                hist.append(r); have.add((r.get("basDt"), r.get("scrsItmsKcdNm")))
    json.dump(hist, open(path, "w"), ensure_ascii=False)
    print("[ksd] 일별 종류별 발행·만기", len(hist))


if __name__ == "__main__":
    if not KEY:
        print("[ksd] DATA_GO_KR_KEY 없음 → 건너뜀 (README 참고)"); sys.exit(0)
    ops = resolve()
    if "kind_stat" in ops:
        kind_stat(ops, days=int(os.environ.get("KSD_DAYS", "45")))
    else:
        print("[ksd] 종류별 발행만기 오퍼레이션을 찾지 못함 → 포털 명세 확인 필요")
