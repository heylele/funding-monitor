"""메자닌 공시 원문 파싱: 배정 대상자(인수자), 콜옵션(매도청구권) 비율·행사자, 풋옵션(조기상환청구) 개시일
대상: data/raw/mezz.json 중 납입일 2023년 이후(기본) · 결과 캐시 data/raw/mezz_docs.json
"""
import io, json, os, re, sys, time, zipfile, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "raw")
KEY = (os.environ.get("DART_API_KEY") or open(os.path.expanduser("~/.config/dart/key")).read()).strip()
SINCE = sys.argv[1] if len(sys.argv) > 1 else "2023-01-01"


def fetch(rcept):
    url = "https://opendart.fss.or.kr/api/document.xml?" + urllib.parse.urlencode({"crtfc_key": KEY, "rcept_no": rcept})
    for i in range(3):
        try:
            with urllib.request.urlopen(url, timeout=40) as r:
                b = r.read()
            z = zipfile.ZipFile(io.BytesIO(b))
            return "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist())
        except Exception:
            time.sleep(2 * (i + 1))
    return None


strip = lambda h: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).strip()


def num(s):
    s = re.sub(r"[^\d.]", "", s or "")
    try: return float(s) if s else None
    except ValueError: return None


def allottees(xml):
    i = xml.find("대상자별 사채발행내역")
    if i < 0: return []
    j = xml.find("<TABLE", i); k = xml.find("</TABLE>", j)
    if j < 0 or j - i > 3000: return []
    out = []
    for tr in re.findall(r"<TR[^>]*>(.*?)</TR>", xml[j:k], re.S):
        cells = [strip(c) for c in re.findall(r"<T[DEU][^>]*>(.*?)</T[DEU]>", tr, re.S)]
        if len(cells) >= 3 and not cells[0].startswith("발행") and cells[0] not in ("-", "합계", "계") \
                and not re.search(r"작\s*성\s*책\s*임|대\s*표\s*이\s*사|성\s*명|전\s*화", cells[0]):
            amt = next((num(c) for c in reversed(cells) if re.fullmatch(r"[\d,]{5,}", c.replace(" ", ""))), None)
            out.append({"name": cells[0][:60], "rel": (cells[1] if cells[1] != "-" else "")[:40], "amt": amt})
    return out[:30]


DATE = re.compile(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일")


def options(text, pay=None):
    o = {}
    for mm in re.finditer(r"매도청구권", text):
        seg = text[mm.start():mm.start() + 700]
        m = re.search(r"(?:권면|사채원금|본 사채|본사채|총액|원금)[^%]{0,60}?(\d{1,3}(?:\.\d+)?)\s*%", seg)
        if m and 5 <= float(m.group(1)) <= 100:
            o["call_pct"] = float(m.group(1)); break
    m = re.search(r"매도청구권.{0,600}", text)
    if m and re.search(r"최대주주|대표이사|특수관계", m.group(0)): o["call_insider"] = True
    body = text[text.find("기타 투자판단"):] if "기타 투자판단" in text else text
    cands = []
    for mm in re.finditer(r"조기상환", body):
        for d in DATE.finditer(body[mm.start():mm.start() + 1500]):
            ds = f"{d.group(1)}-{int(d.group(2)):02d}-{int(d.group(3)):02d}"
            try: __import__("datetime").date.fromisoformat(ds)
            except ValueError: continue
            if pay and ds > pay: cands.append(ds)
        if cands: break
    if cands: o["put_from"] = min(cands)
    m = re.search(r"조기상환청구.{0,600}?매\s*(\d{1,2})\s*개월", text)
    if m: o["put_every_m"] = int(m.group(1))
    return o


def parse(arg):
    rcept, pay = arg
    xml = fetch(rcept)
    if not xml: return rcept, None
    text = strip(xml)
    return rcept, {"allot": allottees(xml), **options(text, pay)}


if __name__ == "__main__":
    mezz = json.load(open(os.path.join(RAW, "mezz.json")))
    path = os.path.join(RAW, "mezz_docs.json")
    cache = json.load(open(path)) if os.path.exists(path) else {}
    todo = [(m["rcept_no"], m.get("pay")) for m in mezz if (m.get("pay") or m.get("board") or "") >= SINCE and m.get("amt") and m["rcept_no"] not in cache]
    print("[docs] 대상", len(todo), flush=True)
    n = 0
    with ThreadPoolExecutor(6) as ex:
        for r, v in ex.map(parse, todo):
            if v is not None: cache[r] = v
            n += 1
            if n % 200 == 0:
                json.dump(cache, open(path, "w"), ensure_ascii=False); print("[docs]", n, flush=True)
    json.dump(cache, open(path, "w"), ensure_ascii=False)
    print("[docs] 완료", len(cache))
