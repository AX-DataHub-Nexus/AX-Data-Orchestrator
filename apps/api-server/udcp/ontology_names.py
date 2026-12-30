"""Readable Korean labels and English api names from table and column names, without AI (ADR-0019 §4 step 1).

A small glossary of business words, both ways, plus the abbreviations Korean in-house systems use (CUST_NM, REG_DT).
A name it does not know keeps its own words: a wrong Korean label would mislead more than an English one.
"""
import re

_GLOSSARY = """id:ID no:번호 number:번호 num:번호 code:코드 key:키 seq:순번 name:이름 title:제목 label:이름표 type:유형 kind:종류 status:상태
state:상태 category:분류 group:그룹 class:등급 grade:등급 level:단계 rank:순위 description:설명 memo:메모 note:메모 comment:의견 remark:비고
customer:고객 user:사용자 member:회원 employee:직원 staff:직원 manager:관리자 owner:담당자 person:사람 patient:환자 doctor:의사 student:학생 teacher:교사
driver:기사 supplier:공급사 vendor:거래처 partner:협력사 company:회사 branch:지점 store:매장 shop:매장 warehouse:창고 department:부서 team:팀 office:사무실
product:상품 item:품목 goods:상품 material:자재 part:부품 brand:브랜드 model:모델 option:옵션 stock:재고 inventory:재고 order:주문 purchase:구매 sale:판매
line:라인 detail:상세 invoice:청구서 payment:결제 refund:환불 return:반품 delivery:배송 shipping:배송 shipment:출하 shipped:출하 contract:계약 quote:견적 receipt:영수증
coupon:쿠폰 cart:장바구니 review:후기 rating:평점 score:점수 point:포인트 visit:방문 booking:예약 reservation:예약 appointment:예약 treatment:진료 prescription:처방
drug:약품 disease:질병 symptom:증상 equipment:설비 machine:기계 process:공정 lot:로트 batch:배치 inspection:검사 defect:불량 result:결과 value:값 judge:판정
plan:계획 production:생산 maintenance:정비 downtime:정지 log:기록 history:이력 event:이벤트 issue:이슈 ticket:문의 task:작업 project:프로젝트 schedule:일정
price:가격 amount:금액 cost:비용 fee:수수료 total:총 subtotal:소계 tax:세금 discount:할인 rate:비율 ratio:비율 percent:퍼센트 balance:잔액 budget:예산
salary:급여 revenue:매출 profit:이익 currency:통화 quantity:수량 count:건수 unit:단위 size:크기 weight:무게 height:높이 width:너비 length:길이 volume:부피
temperature:온도 humidity:습도 pressure:압력 min:최소 max:최대 average:평균 sum:합계 date:날짜 time:시각 year:연도 month:월 day:일 week:주 start:시작 end:종료
due:마감 birth:생년월일 birthday:생일 age:나이 gender:성별 sex:성별 email:이메일 phone:전화번호 mobile:휴대전화 fax:팩스 address:주소 zip:우편번호 postal:우편
city:도시 region:지역 country:국가 district:구역 floor:층 room:방 seat:좌석 latitude:위도 longitude:경도 url:주소(URL) image:이미지 file:파일 color:색상
created:생성 updated:수정 deleted:삭제 registered:등록 joined:가입 ordered:주문 paid:결제 cancelled:취소 completed:완료 approved:승인 requested:요청 received:접수
hired:입사 hire:입사 install:설치 active:사용 enabled:사용 use:사용 parent:상위 child:하위 first:첫 last:마지막 method:방법 channel:채널 source:출처 reason:사유 result:결과
version:버전 language:언어 menu:메뉴 role:역할 account:계정 bank:은행 card:카드 vehicle:차량 car:차량 route:경로 station:역 referrer:추천인 shipper:화주 spec:규격 charge:담당"""
KO = {}
for _w in _GLOSSARY.split():
    _en, _ko = _w.split(":", 1)
    KO.setdefault(_en, _ko)
ABBREVIATION = dict(x.split(":") for x in """cd:code nm:name dt:date tm:time amt:amount qty:quantity cnt:count prc:price addr:address tel:phone cust:customer prod:product
emp:employee dept:department mgr:manager reg:registered upd:updated crt:created mod:updated del:deleted yn:yn stat:status sts:status desc:description rmk:remark
inv:invoice pay:payment ord:order dlv:delivery acct:account biz:company mem:member usr:user grp:group lvl:level avg:average tot:total pct:percent eqp:equipment
equip:equipment insp:inspection rslt:result inst:install chrg:charge whse:warehouse wh:warehouse sup:supplier ven:vendor mat:material mtrl:material temp:temperature val:value
hist:history num:number""".split())
EN = {}
for _en, _ko in KO.items():
    EN.setdefault(_ko, _en)
EN |= dict(x.split(":") for x in "명:name 이름:name 일자:date 일시:datetime 일:date 날짜:date 여부:yn 번호:no 코드:code 아이디:id 유저:user 상품명:product_name 단가:unit_price 수령:receive 담당의:doctor 진료과:clinic_department 진료비:treatment_fee".split())
_LONGEST = max(map(len, EN))
MAX_NAME = 100  # characters read for words: more adds nothing and a source chooses the length
NOISE = {"tbl", "tb", "mst", "master", "info", "dim", "fact", "public", "dbo", "csv", "xlsx", "json", "jsonl", "tsv", "data", "table", "list"}
KO_NOISE = re.compile(r"[\s_]*(목록|리스트|데이터|테이블|마스터|정보)$")
ID_WORDS = {"id", "no", "code", "key", "uuid", "seq", "number", "sku"}

_CHO = "g kk n d tt r m b pp s ss  j jj ch k t p h".split(" ")
_JUNG = "a ae ya yae eo e yeo ye o wa wae oe yo u wo we wi yu eu ui i".split(" ")
_JONG = " k k k n n n t l k m l l l p l m p p t t ng t t k t p t".split(" ")


def romanize(s: str) -> str:
    out = ""
    for ch in s:
        n = ord(ch) - 0xAC00
        out += _CHO[n // 588] + _JUNG[n % 588 // 28] + _JONG[n % 28] if 0 <= n < 11172 else ch
    return out


def _singular(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and re.search(r"(ss|x|ch|sh)es$", w):
        return w[:-2]
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")) else w


def _korean(run: str) -> list[str]:
    """'고객번호' -> ['customer', 'no'] by longest known word first; an unknown stretch is romanized whole."""
    out, unknown, i = [], "", 0
    while i < len(run):
        w = next((run[i:j] for j in range(min(len(run), i + _LONGEST), i, -1) if run[i:j] in EN and (j - i > 1 or i > 0 or len(run) == 1)), None)
        if w is None:
            unknown += run[i]
            i += 1
            continue
        if unknown:
            out.append(romanize(unknown))
            unknown = ""
        out += EN[w].split("_")
        i += len(w)
    return out + ([romanize(unknown)] if unknown else [])


def words(name: str) -> list[str]:
    """English words of a name: 'CUST_NM' -> ['customer', 'name'], '고객번호' -> ['customer', 'no']."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name[:MAX_NAME])
    out: list[str] = []
    for w in re.findall(r"[가-힣]+|[A-Za-z]+|\d+", s):
        out += _korean(w) if "가" <= w[0] <= "힣" else [ABBREVIATION.get(w.lower(), w.lower())]
    return out


def api_name(ws: list[str], fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", "_".join(ws).lower()).strip("_")
    s = s if s[:1].isalpha() else f"{fallback}_{s}".strip("_")
    return s[:50].strip("_")


def object_words(dataset: str) -> list[str]:
    name = KO_NOISE.sub("", dataset.strip()) or dataset
    ws = [_singular(w) for w in words(name)]
    return [w for w in ws if w not in NOISE and not (len(w) == 1 and len(ws) > 1)] or ws or ["object"]


def _ko(w: str) -> str | None:
    return KO.get(w) or KO.get(_singular(w))


def label(name: str, ws: list[str] | None = None) -> str:
    """The Korean label of a column or table name. Hangul names are already labels."""
    if re.search(r"[가-힣]", name):
        return re.sub(r"[_\s]+", " ", KO_NOISE.sub("", name) if ws else name).strip()[:100] or name[:100]
    ws = ws or words(name)
    if len(ws) > 1 and ws[-1] in ("at", "on"):
        ws, tail = ws[:-1], ["시각" if ws[-1] == "at" else "날짜"]
    elif len(ws) > 1 and ws[-1] == "yn" or len(ws) > 1 and ws[0] in ("is", "has"):
        ws, tail = [w for w in ws if w not in ("is", "has", "yn")], ["여부"]
    else:
        tail = []
    got = [_ko(w) for w in ws]
    if not got or sum(g is None for g in got) * 2 >= len(got):  # mostly unknown: keep the original words
        return re.sub(r"[_\s.]+", " ", name).strip()[:100] or name[:100]
    out = [g or w for g, w in zip(got, ws)] + tail
    return " ".join(x for i, x in enumerate(out) if i == 0 or x != out[i - 1])[:100]
