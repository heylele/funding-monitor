# 기업 자금조달 시장 모니터 (funding-monitor)

국내 발행시장에서 **얼마가, 어떤 수단(공모 회사채 / CB·BW·EB)으로, 언제 만기가 몰려 있는지**를 연·월·주·일 단위로 보는 대시보드.

## 구성
| 파일 | 역할 |
|---|---|
| `collectors/dart_collect.py` | DART: 메자닌 발행결정(CB·BW·EB, 상장+공시대상 비상장, 회차·금액·금리·전환가·리픽싱·자금용도) + 공모 회사채(증권신고서 채무증권, 트랜치별 금액·납입일·만기일) |
| `collectors/dart_docs.py` | 메자닌 공시 원문 파싱: 배정 대상자(인수자), 콜옵션 비율·최대주주측 행사 여부, 풋 개시일 (캐시 `data/raw/mezz_docs.json`) |
| `collectors/dart_bond_docs.py` | 공모채 원문 파싱: 증권발행실적보고서(신용등급·기관 배정 건수) + 마지막 [발행조건확정] 신고서(확정 이자율·개별민평 대비 가산금리) |
| `collectors/dart_bookbuild.py` | 공모채 수요예측 결과(투자설명서): 회차별 참여 건수·금액·경쟁률 → 최초 모집금액·증액 배수·미달. 2019년부터 남은 것을 최근 것부터, 실행당 40분 예산으로 조금씩 채움 |
| `collectors/ecos_collect.py` | 한국은행 ECOS: 국고3년·회사채 AA-/BBB-·CP·기준금리(일별), 상세채권통계 분기 순발행·잔액(사모·금융채 포함 전체 시장) |
| `collectors/ksd_collect.py` | 금융위원회·예탁결제원 채권기본정보(공공데이터포털): 월말 잔존 스냅샷을 ISIN으로 합쳐 사모채·은행채·여전채·ABS·공사채 발행/만기 재구성(2020-07~). 최신 잔액은 `ksd_live.json` |
| `build.py` | 집계·만기벽·오버행·특이점 플래그 → `docs/data.json` |
| `docs/index.html` | 대시보드 (GitHub Pages) |

## 배포 (sector-monitor와 같은 방식)
1. 새 저장소 `funding-monitor` 생성 후 이 폴더 전체 push (`data/raw`의 백필 데이터 포함)
2. Settings → Secrets → Actions: `DART_API_KEY`, `ECOS_API_KEY`, (선택) `DATA_GO_KR_KEY`
3. Settings → Pages: Branch `main`, 폴더 `/docs`
4. Actions → update-data → Run workflow (처음 한 번). 이후 평일 18:17 자동 갱신

## 공공데이터포털 키 (선택, 권장)
data.go.kr에서 `금융위원회_채권발행정보`(15043421), `금융위원회_채권기본정보`(15059592) 활용신청 → 일반 인증키(Decoding)를 `DATA_GO_KR_KEY`로 등록.
첫 실행 때 오퍼레이션명을 자동 탐색해 `data/raw/ksd_ops.json`에 기록. 이용허락 공공누리 2유형(상업적 이용 금지) → 개인 모니터링 용도.

## 한계
- 전체 채권시장(예탁원)은 2020-07 이후 발행분만, 1개월 미만 초단기물 일부 누락 가능. CP·전단채 발행은 아직 미포함
- 공모 회사채는 DART 증권신고서 기준이라 일괄신고(은행채·카드·캐피탈 상당수)와 사모채 제외 → 전체 규모는 ECOS 분기 / 예탁원 일별로 보완
- 메자닌 만기벽은 명목 만기(전환·풋·조기상환 미차감)
- 공시의무 없는 비상장사 메자닌은 미포함(등기·감사보고서 단계에서 보강 예정)
- 금융사 분류는 발행사명 키워드 근사
