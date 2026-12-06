"""ECOS 수집기: 일별 시장금리 + 분기 채권 순발행/잔액(상세채권통계, 사모 포함 전체 시장)
키: 환경변수 ECOS_API_KEY 또는 ~/.config/ecos/key
출력: data/raw/rates.json, data/raw/ecos_bond_q.json
"""
import datetime as dt, json, os, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
os.makedirs(RAW, exist_ok=True)
KEY = (os.environ.get("ECOS_API_KEY") or open(os.path.expanduser("~/.config/ecos/key")).read()).strip()


def search(stat, cyc, start, end, *items):
    path = "/".join([stat, cyc, start, end] + list(items))
    url = f"https://ecos.bok.or.kr/api/StatisticSearch/{KEY}/json/kr/1/100000/{path}"
    with urllib.request.urlopen(url, timeout=60) as r:
        d = json.loads(r.read().decode("utf-8"))
    return d.get("StatisticSearch", {}).get("row", [])


RATES = {"ktb1": "010190000", "ktb3": "010200000", "ktb5": "010200001", "ktb10": "010210000", "aa3": "010300000", "bbb3": "010320000", "cp91": "010503000", "cd91": "010502000"}


def rates(start="20190101"):
    end = dt.date.today().strftime("%Y%m%d")
    out = {}
    for k, code in RATES.items():
        for r in search("817Y002", "D", start, end, code):
            out.setdefault(r["TIME"], {})[k] = float(r["DATA_VALUE"])
    for r in search("722Y001", "D", start, end, "0101000"):  # 한국은행 기준금리
        out.setdefault(r["TIME"], {})["base"] = float(r["DATA_VALUE"])
    rows = [{"d": f"{t[:4]}-{t[4:6]}-{t[6:]}", **v} for t, v in sorted(out.items())]
    last = None  # 기준금리는 변경일에만 값 → 앞값 채움
    for r in rows:
        last = r.get("base", last); r["base"] = last
    return [r for r in rows if "ktb3" in r]


def bond_q():
    """282Y003 순발행액(시가), 282Y001 발행잔액(명목): 비금융법인·금융법인, 국내시장, 단기/장기"""
    out = {}
    for stat, tag in (("282Y003", "net"), ("282Y001", "bal")):
        for sec in ("A14", "A11"):
            for mat in ("D01", "D02"):
                try:
                    rows = search(stat, "Q", "2018Q1", "2030Q4", sec, mat)
                except Exception as e:
                    print("ecos", stat, sec, mat, e); rows = []
                for r in rows:
                    out.setdefault(r["TIME"], {})[f"{tag}_{sec}_{mat}"] = float(r["DATA_VALUE"])
    return [{"q": t, **v} for t, v in sorted(out.items())]


if __name__ == "__main__":
    r = rates(); json.dump(r, open(os.path.join(RAW, "rates.json"), "w"))
    q = bond_q(); json.dump(q, open(os.path.join(RAW, "ecos_bond_q.json"), "w"))
    print("rates", len(r), r[-1]); print("bond_q", len(q), q[-1] if q else None)
