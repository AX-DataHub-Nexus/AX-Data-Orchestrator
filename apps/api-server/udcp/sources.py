"""Open data directory: where public data lives, how its key is issued, and a few tested request shapes.

Each entry is a connection preset (presets.py merges them), so the console's connect flow, the key vault, the
connection test and dataset ingest work unchanged. Extra fields:
- key_query: the key goes in this query parameter; key_in_path: the key goes where "{key}" sits in the path
- signup_url / approval: where the user applies for the key and how long approval takes (the only thing we ask for)
- topics: words the relevance check (finddata) reads; samples: request shapes the assistant can turn into a dataset
- steps: how to get the key, in order (else key_steps' general ones); area: "KR" (domestic entries), "US", "nations"
  (one row a country, nothing below it) or "world"
- sample extras: example = what the request brings as it stands, region = the only region it covers, region_param = the
  query parameter that takes a Korean 시·도 name
- error_markers: (bytes, state[, error code]) for APIs that name the error in the body, whatever the HTTP status
- key_pattern: what a key of this source can look like; anything else is refused before it is sent

Facts come from each provider's official guide (docs_url), read 2026-12-27. Nothing here is "connected" until a
connection test with the user's own key passes.
"""

KR, GLOBAL = "공개 데이터 (국내)", "공개 데이터 (해외)"


def _src(name, category, endpoint, test_path, description, topics, docs_url, signup_url=None, samples=(), **kw):
    keyless = signup_url is None
    kw.setdefault("key_label", "" if keyless else "인증키")
    return dict(name=name, category=category, endpoint=endpoint, test_path=test_path, description=description,
                topics=list(topics), docs_url=docs_url, signup_url=signup_url, samples=list(samples),
                auth=kw.pop("auth", None) or (["none"] if keyless else ["api_key"]), key_placeholder="", **kw)


def _s(title, path, records_path="", page_param=None, notes="", **extra):
    return {"title": title, "path": path, "records_path": records_path, "page_param": page_param, "notes": notes} | extra


# Left out (2026-12-27): KRX (new keys stopped
# 2026-12-24), 한전 전력데이터 (service suspended), 네이버 검색 (two secrets), 네이버 데이터랩 (POST), 브이월드 (terms forbid
# storing results), 고용24 (XML; not looked at again since XML is read), SGIS (token exchange), 법제처 (caller IP registration), Eurostat/OECD/IMF/
# Open-Meteo (SDMX, JSON-stat or column-shaped bodies need a decoder). shortcut: revisit when ingest gains those.
# data.go.kr gateway: one key for every API, but each API needs its own 활용신청. Codes: the portal's own table
# (www.data.go.kr/tcs/dss/selectErrCodePopupView.do, read 2026-12-30). Code 30 means a wrong key or a missing approval:
# the gateway does not say which. Errors came with HTTP 401/403 on 2026-12-30, older services send them with 200.
_DATA_GO_KR_ERRORS = [(b"SERVICE_KEY_IS_NOT_REGISTERED", "PERMISSION_DENIED", "AUTH.KEY_OR_APPROVAL"),
                      (b"SERVICE_ACCESS_DENIED", "PERMISSION_DENIED", "PERM.NOT_APPROVED"),
                      (b"DEADLINE_HAS_EXPIRED", "AUTH_FAILED", "AUTH.EXPIRED"),
                      (b"SERVICE_REQUESTS_PER_SECOND_EXCEEDS", "RATE_LIMITED"),
                      (b"SERVICE_REQUESTS_EXCEEDS", "RATE_LIMITED", "RATE.PROVIDER_DAILY"),
                      (b"SERVICETIMEOUT_ERROR", "TIMEOUT", "TIMEOUT.READ")]
_ECOS_ERRORS = [(b'"CODE":"INFO-100"', "AUTH_FAILED"), (b'"CODE":"ERROR-', "CONNECTION_FAILED")]

SOURCES: dict[str, dict] = {
    "data_go_kr": _src(
        "공공데이터포털", KR, "https://apis.data.go.kr",
        "/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst?pageNo=1&numOfRows=1&dataType=JSON&base_date={hour_ago_date}&base_time={hour_ago}&nx=55&ny=127",
        "정부·공공기관 OpenAPI(부동산, 날씨, 대기질, 관광, 상권 등)를 apis.data.go.kr 하나로 제공하는 국가 포털.",
        ["공공데이터", "open data", "정부", "날씨", "weather", "기상", "예보", "대기질", "미세먼지", "air quality",
         "부동산", "관광", "여행", "축제", "상권", "상가", "소상공인", "업종",
         "농산물", "도매시장", "경락", "경매", "수산물", "농수산", "가격"],
        "https://www.data.go.kr/ugs/selectPublicDataUseGuideView.do", "https://www.data.go.kr/",
        approval="API마다 활용신청 필요 (대부분 개발계정 자동승인)", key_query="serviceKey", key_label="일반 인증키 (Decoding)",
        steps=["아래 신청 페이지를 열고 공공데이터포털에 로그인해요.", "'활용신청'을 누르고 쓰는 목적을 적어 신청해요.",
               "승인되면 마이페이지에서 '일반 인증키 (Decoding)'를 복사해요.", "아래 칸에 붙여 넣어요."],
        error_markers=_DATA_GO_KR_ERRORS, key_pattern=r"[A-Za-z0-9+/]{20,}={0,2}",
        note="키 하나로 여러 API를 쓰지만 API마다 '활용신청'을 해야 해요. 연결 시험에는 기상청 단기예보를 쓰니 그 API도 신청해 주세요. 마이페이지의 일반 인증키(Decoding)를 붙여넣으면 돼요.",
        samples=[
            _s("기상청 단기예보", "/1360000/VilageFcstInfoService_2.0/getVilageFcst?pageNo=1&numOfRows=1000&dataType=JSON&base_date={yesterday}&base_time=2300&nx=55&ny=127",
               "response.body.items.item", "pageNo", "base_date는 최근 1일 이내({yesterday}·{today} 자리표시가 요청 때 채워짐), base_time은 0200·0500·…·2300 발표시각, nx·ny는 예보 격자. 항목: category, fcstDate, fcstTime, fcstValue. 날씨 기온 강수", apply="15084084", region="서울", example="서울 부근(격자 55, 127)"),
            _s("에어코리아 시도별 실시간 대기오염", "/B552584/ArpltnInforInqireSvc/getCtprvnRltmMesureDnsty?returnType=json&numOfRows=100&pageNo=1&sidoName=%EC%84%9C%EC%9A%B8&ver=1.0",
               "response.body.items", "pageNo", "sidoName은 전국·서울·부산 등(URL 인코딩). 에어코리아도 따로 활용신청(심의승인일 수 있음). 항목: stationName, dataTime(측정 시각), pm10Value(미세먼지), pm25Value(초미세먼지)", region="서울", region_param="sidoName", apply="15073861"),
            _s("소상공인 상가(상권)정보 행정동별 업소", "/B553077/api/open/sdsc2/storeListInDong?divId=adongCd&key=1168064000&pageNo=1&numOfRows=1000&type=json",
               "body.items", "pageNo", "divId는 ctprvnCd·signguCd·adongCd, key는 그 코드. indsLclsCd 등으로 업종 필터. 상호, 업종, 주소. 목록 위치는 첫 적재 때 확인", region="서울", example="서울 강남구 역삼1동"),
            # XML only. 시·군·구 and month are required; the form asks for the place (connectform.data_go_kr)
            _s("국토교통부 아파트 매매 실거래가 상세", "/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev?LAWD_CD=11680&DEAL_YMD={last_month}&pageNo=1&numOfRows=1000",
               "response.body.items.item", "pageNo", "data.go.kr/data/15126468 활용신청 필요. 한 번에 시·군·구 하나의 한 달치. 부동산 거래. 항목: aptNm 단지명, dealAmount 거래금액(만원), excluUseAr 전용면적, umdNm 법정동, floor 층, buildYear 건축년도, dealYear·dealMonth·dealDay 계약일", apply="15126468"),
            # 거래정산일자(cond[trd_clcln_ymd::EQ], YYYY-MM-DD) is required; without it the API answers 정상 with 0 rows
            _s("전국 공영도매시장 실시간 경매 (aT)", "/B552845/katRealTime2/trades2?pageNo=1&numOfRows=1000&returnType=json&cond[trd_clcln_ymd::EQ]={yesterday_iso}",
               "response.body.items.item", "pageNo", "data.go.kr/data/15141808 활용신청 필요. 정산일자 필수(일요일은 경매 없음). 시장·품목 코드로 좁히기: cond[whsl_mrkt_cd::EQ]=110001(서울가락), cond[gds_lclsf_cd::EQ]=08. 항목: scsbd_dt 낙찰일시, whsl_mrkt_nm 시장, corp_nm 법인, gds_sclsf_nm 품목, scsbd_prc 낙찰가, qty 물량, unit_nm 단위, plor_nm 산지. 농산물 수산물 도매가격 경락가격, 날짜 가격", example="어제 전국 경매", apply="15141808"),
            _s("부산 국제수산물도매시장 일별 가격", "/6260000/KjMarketCost/getDailyCost?pageNo=1&numOfRows=100&resultType=json",
               "response.body.items.item", "pageNo", "data.go.kr/data/15058271 활용신청 필요. 수산물 도매가격: 품목, 날짜, 최고가, 최저가, 평균가. 목록 위치는 첫 적재 때 확인",
               region="부산", apply="15058271"),
            _s("수산물 품목별 수출입 (해양수산부)", "/1192000/select0070List/getselect0070List?pageNo=1&numOfRows=100&type=json",
               "response.body.items.item", "pageNo", "data.go.kr/data/15056556 활용신청 필요. 목록 위치는 첫 적재 때 확인", apply="15056556"),
            _s("한국관광공사 TourAPI 키워드 검색", "/B551011/KorService2/searchKeyword2?keyword=%EA%B2%BD%EB%B3%B5%EA%B6%81&MobileOS=ETC&MobileApp=UDCP&_type=json&pageNo=1&numOfRows=100",
               "response.body.items.item", "pageNo", "MobileOS·MobileApp 필수. 축제는 searchFestival2?eventStartDate=YYYYMMDD", example="검색어 '경복궁'"),
        ]),
    "kosis": _src(
        "KOSIS 국가통계포털", KR, "https://kosis.kr/openapi",
        "/statisticsList.do?method=getList&vwCd=MT_ZTITLE&parentId=A&format=json&jsonVD=Y",
        "국가승인통계(인구, 고용, 물가, 지역 통계 등) 통계표를 JSON으로 제공.",
        ["국가통계", "통계", "statistics", "인구", "population", "고용", "실업", "물가", "가구", "지역통계", "KOSIS"],
        "https://kosis.kr/openapi/devGuide/devGuide_0201List.do",
        "https://kosis.kr/openapi/serviceUse/serviceUseUnityReg_01Detail.do", approval="즉시", key_query="apiKey",
        steps=["KOSIS에 회원 가입하고 로그인해요.", "활용신청 화면에 쓰는 목적을 적고 '등록'을 눌러요. 자동으로 승인돼 바로 쓸 수 있어요.", "신청현황의 기본정보에서 인증키를 복사해 아래 칸에 붙여 넣어요."],
        error_markers=[(b'"err":"10"', "AUTH_FAILED"), (b'"err":"11"', "AUTH_FAILED")],
        note="페이지 처리가 없어 한 번에 받아요. format=json&jsonVD=Y를 꼭 붙여요.",
        samples=[
            _s("통계표 목록(주제별)", "/statisticsList.do?method=getList&vwCd=MT_ZTITLE&parentId=A&format=json&jsonVD=Y", "",
               None, "parentId로 하위 목록을 따라가 orgId·tblId를 찾아요"),
            _s("통계 수치(통계표 지정)", "/Param/statisticsParameterData.do?method=getList&orgId=101&tblId=DT_1IN1502&objL1=ALL&itmId=ALL&prdSe=Y&newEstPrdCnt=3&format=json&jsonVD=Y",
               "", None, "orgId·tblId는 통계표, prdSe는 주기(Y/Q/M), newEstPrdCnt는 최근 몇 기간. 행: C1_NM, ITM_NM, PRD_DE, DT, UNIT_NM", example="인구총조사 통계표 하나(DT_1IN1502)"),
        ]),
    "bok_ecos": _src(
        "한국은행 ECOS", KR, "https://ecos.bok.or.kr/api", "/StatisticTableList/{key}/json/kr/1/1/",
        "기준금리, 환율, GDP, 물가, 통화량 등 한국은행 거시경제 통계.",
        ["기준금리", "금리", "interest rate", "환율", "exchange rate", "GDP", "물가", "CPI", "통화량", "경제통계", "macro"],
        "https://ecos.bok.or.kr/api/#/DevGuide/DevSpeciflcation", "https://ecos.bok.or.kr/api/#/AuthKeyApply",
        key_in_path=True, error_markers=_ECOS_ERRORS,
        note="키가 주소 경로에 들어가요. 행 범위(시작/끝 번호)도 경로로 정해요.",
        samples=[
            _s("기준금리(월)", "/StatisticSearch/{key}/json/kr/1/1000/722Y001/M/202401/202612", "StatisticSearch.row", None,
               "경로: 시작행/끝행/통계표코드/주기(A,Q,M,D)/시작기간/끝기간. 행: TIME, DATA_VALUE, ITEM_NAME1, UNIT_NAME"),
            _s("주요지표(연간)", "/StatisticSearch/{key}/json/kr/1/1000/200Y101/A/2015/2025", "StatisticSearch.row"),
            _s("통계표 목록", "/StatisticTableList/{key}/json/kr/1/1000/", "StatisticTableList.row", None, "STAT_CODE를 찾을 때"),
        ]),
    "opendart": _src(
        "OpenDART 전자공시", KR, "https://opendart.fss.or.kr/api", "/company.json?corp_code=00126380",
        "금융감독원 DART 공시 목록, 기업개황, 재무제표 주요계정.",
        ["공시", "disclosure", "재무제표", "재무", "financial statements", "기업", "company", "상장사", "매출", "DART"],
        "https://opendart.fss.or.kr/guide/main.do", "https://opendart.fss.or.kr/uss/umt/EgovMberInsertView.do",
        key_query="crtfc_key", key_pattern=r"[A-Za-z0-9]{40}",  # guide DS001: 인증키(40자리)
        error_markers=[(b'"status":"010"', "AUTH_FAILED"), (b'"status":"011"', "AUTH_FAILED"),
                       (b'"status":"012"', "PERMISSION_DENIED"), (b'"status":"020"', "RATE_LIMITED")],
        note="회사 코드(corp_code 8자리)가 필요해요. 금액은 쉼표가 든 문자열로 와요.",
        samples=[
            _s("공시 검색", "/list.json?corp_code=00126380&bgn_de={today-30}&end_de={today}&page_no=1&page_count=100",
               "list", "page_no", "corp_code가 없으면 기간은 3개월까지. page_count 최대 100", example="삼성전자의 최근 30일 공시"),
            _s("단일회사 주요계정 (재무제표)", "/fnlttSinglAcnt.json?corp_code=00126380&bsns_year=2025&reprt_code=11011", "list",
               None, "reprt_code: 11013 1분기, 11012 반기, 11014 3분기, 11011 사업보고서. 회사 매출액 영업이익 자산 부채 금액", example="삼성전자 2025년 사업보고서"),
        ]),
    "kakao_local": _src(
        "카카오 로컬", KR, "https://dapi.kakao.com", "/v2/local/search/keyword.json?query=%EC%B9%B4%EC%B9%B4%EC%98%A4&size=1",
        "키워드로 장소(POI)를 찾거나 주소를 좌표로 바꾸는 카카오 지도 API.",
        ["장소", "장소검색", "맛집", "매장", "카페", "가게", "위치", "상점", "주소", "좌표", "지오코딩", "POI", "place", "geocoding", "카카오"],
        "https://developers.kakao.com/docs/latest/ko/local/dev-guide", "https://developers.kakao.com/console/app",
        approval="즉시", key_header="Authorization", key_prefix="KakaoAK ", key_label="REST API 키",
        steps=["카카오디벨로퍼스에 로그인해 앱을 하나 만들어요.", "앱 관리 페이지의 [카카오맵] > [사용 설정]에서 상태를 ON으로 바꿔요.",
               "앱의 'REST API 키'를 복사해요.", "아래 칸에 붙여 넣어요."],
        note="앱을 만들면 바로 REST API 키가 나와요. 한 번에 15건, 최대 45페이지까지라 한 검색어로 675건까지 받아요.",
        samples=[
            _s("키워드로 장소 검색", "/v2/local/search/keyword.json?query=%EA%B0%95%EB%82%A8%EC%97%AD%20%EC%B9%B4%ED%8E%98&size=15&page=1",
               "documents", "page", "max_pages는 45 이하. 항목: place_name, category_name, road_address_name(주소), x, y(위치)", example="검색어 '강남역 카페'", region="서울"),
            _s("주소로 좌표 변환", "/v2/local/search/address.json?query=%ED%8C%90%EA%B5%90%EB%A1%9C%20242&size=30&page=1",
               "documents", "page"),
        ]),
    "juso": _src(
        "도로명주소 검색", KR, "https://business.juso.go.kr",
        "/addrlink/addrLinkApi.do?currentPage=1&countPerPage=1&keyword=%ED%8C%90%EA%B5%90%EB%A1%9C&resultType=json",
        "행정안전부 도로명·지번 주소, 우편번호, 행정구역코드 검색.",
        ["주소", "도로명주소", "지번", "우편번호", "행정구역코드", "address", "postal code", "juso"],
        "https://business.juso.go.kr/jst/jstRoadNmAddrApiSearch",
        "https://business.juso.go.kr/jst/jstAddressApiApplicationWrite", approval="즉시", key_query="confmKey",
        key_label="승인키", error_markers=[(b'"errorCode":"E0001"', "AUTH_FAILED"), (b'"errorCode":"E0014"', "AUTH_FAILED")],
        note="개발승인키는 기간이 지나면 만료돼요. 검색 결과가 9천 건을 넘으면 검색어를 좁혀야 해요.",
        samples=[_s("도로명주소 검색", "/addrlink/addrLinkApi.do?currentPage=1&countPerPage=100&keyword=%ED%8C%90%EA%B5%90%EB%A1%9C&resultType=json",
                    "results.juso", "currentPage", example="검색어 '판교로'")]),
    "foodsafety": _src(
        "식품안전나라", KR, "https://openapi.foodsafetykorea.go.kr/api", "/{key}/I0490/json/1/1",
        "식품의약품안전처의 식품 회수·판매중지, 조리식품 레시피, 영양 정보 등.",
        ["식품", "식품안전", "회수", "판매중지", "레시피", "영양", "food safety", "recall", "recipe", "식약처"],
        "https://www.foodsafetykorea.go.kr/apiMain.do",
        "https://www.foodsafetykorea.go.kr/api/newUserApiKey.do?menu_grp=MENU_GRP32&menu_no=691",
        key_in_path=True, approval="신청하면 자동 승인",
        steps=["식품안전나라에 회원 가입하고 로그인해요.", "데이터공개에서 쓸 서비스를 체크하고 'Open-API 이용신청'을 눌러요.",
               "약관에 동의하고 활용 용도를 골라 신청하면 인증키가 바로 나와요.", "인증키를 아래 칸에 붙여 넣어요."],
        error_markers=[(b'"CODE":"INFO-100"', "AUTH_FAILED"), (b'"CODE":"INFO-110"', "PERMISSION_DENIED"),
                                         (b'"CODE":"ERROR-', "CONNECTION_FAILED")],
        note="키가 주소 경로에 들어가요. 서비스마다 활용신청이 필요하고, 한 번에 1,000건까지예요.",
        samples=[
            _s("회수·판매중지 정보", "/{key}/I0490/json/1/1000", "I0490.row"),
            _s("조리식품 레시피", "/{key}/COOKRCP01/json/1/1000", "COOKRCP01.row"),
        ]),
    "world_bank": _src(
        "세계은행 지표 (World Bank)", GLOBAL, "https://api.worldbank.org/v2",
        "/country/KR/indicator/NY.GDP.MKTP.CD?format=json&per_page=1",
        "국가별 GDP, 인구, 개발 지표 수천 개의 연도별 시계열. 키 없이 써요.",
        ["GDP", "국내총생산", "인구", "population", "world bank", "세계은행", "국가비교", "개발지표", "indicators",
         "농업", "agriculture", "식량", "food production", "농림어업", "경지", "농산물"],
        "https://datahelpdesk.worldbank.org/knowledgebase/articles/898581-api-basic-call-structures", approval="즉시", area="nations",
        note="응답이 [메타, 행 목록]이라 목록 위치는 1이에요.",
        samples=[_s("국가별 지표 시계열", "/country/KR;US;JP/indicator/NY.GDP.MKTP.CD?format=json&date=2000:2025&per_page=1000",
                    "1", None, "국가 코드는 ;로 여러 개, 지표 코드 예: SP.POP.TOTL(인구), NY.GDP.PCAP.CD(1인당 GDP)"),
                 _s("식량생산지수 (농업)", "/country/KR/indicator/AG.PRD.FOOD.XD?format=json&date=1990:2025&per_page=100", "1", None,
                    "2014-2016=100 기준. 최신 연도는 value가 null일 수 있어요. 행: date, value"),
                 _s("농림어업 GDP 비중 (%)", "/country/KR;JP;US/indicator/NV.AGR.TOTL.ZS?format=json&date=1990:2025&per_page=300", "1", None,
                    "나라별로 나눠 보면 비교돼요. 행: country.value, date, value"),
                 _s("경지 면적 비율 (%)", "/country/KR/indicator/AG.LND.ARBL.ZS?format=json&date=1990:2025&per_page=100", "1")]),
    "frankfurter": _src(
        "환율 (Frankfurter)", GLOBAL, "https://api.frankfurter.dev/v2", "/rates?base=USD&quotes=KRW",
        "유럽중앙은행 등 중앙은행 공시 환율. 키 없이 써요.",
        ["환율", "원달러", "exchange rate", "currency", "FX", "외환", "달러", "유로", "엔화", "ECB"],
        "https://frankfurter.dev/", approval="즉시", area="nations",
        samples=[_s("기간별 환율", "/rates?from=2026-01-01&to={yesterday_iso}&base=USD&quotes=KRW,JPY,EUR", "", None,
                    "원달러(달러 환율)·엔·유로. 행: date(날짜), base(기준 통화), quote(상대 통화), rate(환율)", example="1달러 기준 원·엔·유로, 2026년부터")]),
    # FDSN event service (https://earthquake.usgs.gov/fdsnws/event/1/, read 2026-12-30): without starttime it answers the last
    # 30 days only; at most 20,000 events a request, newest first. CSV, because its geojson has the time in epoch milliseconds.
    "usgs_earthquake": _src(
        "세계 지진 (USGS)", GLOBAL, "https://earthquake.usgs.gov/fdsnws/event/1", "/query?format=csv&minmagnitude=4.5&limit=1",
        "미국 지질조사국이 모은 전 세계 지진 목록. 키 없이 써요.",
        ["지진", "규모", "진앙", "진원", "earthquake", "magnitude", "seismic", "USGS"],
        "https://earthquake.usgs.gov/fdsnws/event/1/", approval="즉시",
        samples=[_s("규모 4.5 이상 지진", "/query?format=csv&starttime=2026-01-01&minmagnitude=4.5&limit=20000", "", None,
                    "시작일을 바꿀 수 있어요. 행: time(발생 시각, 세계표준시), latitude(위도), longitude(경도), depth(진원 깊이 km), "
                    "mag(규모), place(위치, 영어)", example="규모 4.5 이상, 2026년 1월 1일부터 지금까지")]),
    "bls": _src(
        "미국 노동통계국 (BLS)", GLOBAL, "https://api.bls.gov/publicAPI/v2/timeseries/data", "/CUUR0000SA0",
        "미국 소비자물가(CPI), 고용, 임금 시계열. 키 없이 하루 25회까지 써요.",
        ["CPI", "미국 물가", "인플레이션", "inflation", "고용", "임금", "wages", "labor", "미국"],
        "https://www.bls.gov/developers/api_signature_v2.htm", approval="즉시", area="US",
        samples=[_s("CPI-U 전체 품목", "/CUUR0000SA0?startyear=2016&endyear=2026", "Results.series.0.data", None,
                    "행: year, period(M01~M12), value")]),
    "un_comtrade": _src(
        "유엔 무역통계 (UN Comtrade, 미리보기)", GLOBAL, "https://comtradeapi.un.org/public/v1/preview",
        "/C/A/HS?reporterCode=410&period=2023&partnerCode=0&flowCode=X&cmdCode=TOTAL",
        "국가별·품목(HS)별 수출입 통계. 미리보기는 키 없이 한 번에 500건까지예요.",
        ["무역", "수출", "수입", "trade", "exports", "imports", "HS코드", "HS code", "교역", "관세",
         "수산물", "fish", "곡물", "cereals", "농산물 수입", "농수산", "식품 수입"],
        "https://comtradedeveloper.un.org/", approval="즉시", area="nations",
        samples=[_s("한국 수출 상대국별", "/C/A/HS?reporterCode=410&period=2024&flowCode=X&cmdCode=TOTAL", "data", None,
                    "reporterCode 410=한국, flowCode X=수출 M=수입, cmdCode는 HS 코드(TOTAL=전체)"),
                 _s("한국 수산물 수입 (HS 03)", "/C/A/HS?reporterCode=410&period=2023&cmdCode=03&flowCode=M", "data", None,
                    "partnerCode 0은 세계 합계. 상대국 이름은 비어 있어 partnerCode로 봐요. 행: partnerCode, primaryValue(달러)"),
                 _s("한국 곡물 수입 (HS 10)", "/C/A/HS?reporterCode=410&period=2023&cmdCode=10&flowCode=M", "data", None,
                    "연속 호출하면 429가 날 수 있어요(1초 간격)")]),
    "kamis": _src(
        "KAMIS 농산물유통정보 (aT)", KR, "https://www.kamis.or.kr/service/price",
        "/xml.do?action=dailySalesList&p_returntype=json",
        "농·축·수산물 일별 도매·소매 가격(품목·품종·등급·지역별). 한국농수산식품유통공사 제공.",
        ["농산물", "축산물", "수산물", "농수산", "도매가격", "소매가격", "가격", "시세", "배추", "KAMIS", "agriculture price"],
        "https://www.kamis.or.kr/customer/reference/openapi_list.do",
        "https://www.kamis.or.kr/customer/reference/openapi_write.do", approval="신청 후 발급",
        steps=["KAMIS에 로그인해요. 카카오·네이버·Google 계정으로도 돼요.", "'사용신청'에서 Open-API 이용신청을 적어 내요.", "발급받은 인증키와 신청한 아이디를 아래 칸에 넣어요."],
        auth=["basic"], pair_query=("p_cert_id", "p_cert_key"), user_label="KAMIS 아이디(p_cert_id)", key_label="인증키(p_cert_key)",
        note="아이디와 인증키가 둘 다 필요해요. 부류 코드: 100 식량작물, 200 채소류, 300 특용작물, 400 과일류, 500 축산물, 600 수산물.",
        samples=[
            _s("최근일 주요 품목 가격", "/xml.do?action=dailySalesList&p_returntype=json", "price", None, "가장 최근 조사일의 품목별 가격"),
            _s("일별 부류별 도매가격·소매가격", "/xml.do?action=dailyPriceByCategoryList&p_product_cls_code=02&p_country_code=1101&p_regday={today_iso}&p_convert_kg_yn=N&p_item_category_code=200&p_returntype=json",
               "data.item", None, "농산물 채소류(배추·무·양파 등) 날짜별 가격. p_product_cls_code 01 소매 02 도매, p_item_category_code는 부류, p_country_code 1101=서울. 행: item_name, kind_name, rank(등급), unit, dpr1(당일 가격)…", example="서울 채소류 도매가격", region="서울"),
        ]),
    "fred": _src(
        "FRED 미국 경제데이터", GLOBAL, "https://api.stlouisfed.org/fred", "/series?series_id=GNPCA&file_type=json",
        "세인트루이스 연준의 미국·세계 경제 시계열(금리, 물가, 실업률 등 80만 개).",
        ["미국 금리", "기준금리", "interest rate", "inflation", "실업률", "unemployment", "FRED", "경제 시계열", "미국경제"],
        "https://fred.stlouisfed.org/docs/api/fred/series_observations.html", "https://fredaccount.stlouisfed.org/apikeys",
        approval="즉시", key_query="api_key", key_pattern=r"[a-z0-9]{32}",
        steps=["FRED 계정에 로그인해요. 없으면 먼저 만들어요.", "'API Keys' 화면에서 키를 신청해요.", "영문 소문자와 숫자 32자리 키를 아래 칸에 붙여 넣어요."],
        key_label="API 키", area="US",
        note="FRED 약관상 키는 워크스페이스마다 각자 발급받아야 해요.",
        samples=[_s("시계열 관측값", "/series/observations?series_id=FEDFUNDS&file_type=json&observation_start=2015-01-01",
                    "observations", None, "series_id 예: FEDFUNDS(연방기금금리), CPIAUCSL(CPI), UNRATE(실업률). 행: date, value")]),
    "coingecko": _src(
        "CoinGecko 암호화폐", GLOBAL, "https://api.coingecko.com/api/v3", "/ping",
        "암호화폐 가격, 시가총액, 거래량(원화 기준 포함).",
        ["암호화폐", "코인", "비트코인", "bitcoin", "crypto", "시가총액", "market cap", "코인시세"],
        "https://docs.coingecko.com/v3.0.1/reference/authentication", "https://www.coingecko.com/en/api/pricing",
        approval="즉시", key_header="x-cg-demo-api-key",
        steps=["CoinGecko API 가격 화면에서 'Create Free Account'를 눌러 가입해요.", "Developer's Dashboard의 'API Keys'에서 '+ Add New Key'를 눌러요.",
               "만들어진 키를 아래 칸에 붙여 넣어요."],
        key_label="Demo API 키",
        note="무료(Demo) 키는 월 1만 회이고 출처 표시가 필요해요.",
        samples=[_s("원화 기준 시총 상위", "/coins/markets?vs_currency=krw&per_page=250&page=1", "", "page")]),
    "openweathermap": _src(
        "OpenWeatherMap 날씨", GLOBAL, "https://api.openweathermap.org/data/2.5", "/weather?lat=37.57&lon=126.98",
        "전 세계 현재 날씨, 5일·3시간 예보, 대기오염.",
        ["날씨", "weather", "예보", "forecast", "기온", "temperature", "해외 날씨", "대기오염"],
        "https://openweathermap.org/forecast5", "https://home.openweathermap.org/users/sign_up",
        approval="이메일 인증 후 최대 2시간", key_query="appid",
        steps=["OpenWeather에 가입하고 메일 주소를 인증해요.", "내 계정의 'API keys'에서 키를 복사해요. 가입 뒤 최대 2시간이 지나야 켜져요.",
               "아래 칸에 붙여 넣어요."],
        key_label="API 키",
        samples=[_s("5일·3시간 예보", "/forecast?lat=37.57&lon=126.98&units=metric&lang=kr", "list")]),
    "kma_apihub": _src(
        "기상청 API허브", KR, "https://apihub.kma.go.kr/api",
        "/typ02/openApi/VilageFcstInfoService_2.0/getUltraSrtNcst?pageNo=1&numOfRows=1&dataType=JSON&base_date={hour_ago_date}&base_time={hour_ago}&nx=55&ny=127",
        "기상청 관측·예보·레이더·지진 자료를 인증키 하나로 제공하는 공식 허브(공식 OpenAPI 명세 있음).",
        ["날씨", "weather", "기상", "관측", "예보", "forecast", "ASOS", "기온", "강수", "태풍", "지진"],
        "https://apihub.kma.go.kr/", "https://apihub.kma.go.kr/", key_query="authKey", approval="일반회원 자동 승인",
        steps=["기상청 API허브에 회원 가입하고 휴대전화를 인증해요.", "쓸 API의 활용신청을 해요.", "마이페이지에서 인증키를 복사해 아래 칸에 붙여 넣어요."],
       
        openapi_url="https://apihub.kma.go.kr/specs/openapi.yml",
        error_markers=[(b'"status":401', "AUTH_FAILED"), (b'"status":403', "PERMISSION_DENIED")],
        note="회원 가입 후 휴대전화 인증을 해야 키를 쓸 수 있고, API마다 활용신청을 해요.",
        samples=[
            _s("단기예보(typ02)", "/typ02/openApi/VilageFcstInfoService_2.0/getVilageFcst?pageNo=1&numOfRows=1000&dataType=JSON&base_date={yesterday}&base_time=2300&nx=55&ny=127",
               "response.body.items.item", "pageNo", "공공데이터포털 단기예보와 같은 인자"),
        ]),
    "huggingface": _src(
        "Hugging Face 데이터셋", GLOBAL, "https://datasets-server.huggingface.co", "/splits?dataset=stanfordnlp/imdb",
        "Hugging Face Hub의 공개 데이터셋(텍스트, 표, 평가셋)을 Dataset Viewer API로 행 단위로 읽어요. 키 없이 써요.",
        ["hugging face", "huggingface", "허깅페이스", "데이터셋", "dataset", "오픈소스", "open source", "학습 데이터",
         "training data", "nlp", "말뭉치", "corpus", "벤치마크"],
        "https://huggingface.co/docs/dataset-viewer/rows", approval="즉시",
        note="공개 데이터셋만 읽어요(gated·비공개는 아직 안 돼요). 한 번에 100행, parquet로 변환된 데이터셋만 돼요.",
        samples=[_s("데이터셋 행 읽기", "/rows?dataset=stanfordnlp/imdb&config=plain_text&split=train&offset=0&length=100", "rows",
                    None, "dataset·config·split은 /splits?dataset=… 응답의 값. 행: row.<열 이름>", example="영화평 데이터셋(imdb)")]),
}


# Sources with no programmatic read here: the connect form tells what to fetch and how (connectform.OVERRIDES).
# Not presets: nothing can be connected or "tested" for them. Facts: each official guide, read 2026-12-29.
GUIDES: dict[str, dict] = {
    "aihub": dict(name="AI Hub (한국지능정보사회진흥원)", category=KR, auth=["api_key"], key_label="API 키",
                  description="인공지능 학습용 데이터(영상, 음성, 텍스트, 헬스케어 등)를 데이터셋 단위 묶음 파일로 제공하는 국가 AI 데이터 플랫폼.",
                  topics=["ai hub", "aihub", "에이아이허브", "학습용 데이터", "학습데이터", "ai 데이터", "인공지능 데이터", "말뭉치",
                          "음성 데이터", "영상 데이터", "이미지 데이터", "라벨링"],
                  docs_url="https://www.aihub.or.kr/devsport/apishell/list.do", signup_url="https://www.aihub.or.kr/devsport/apishell/list.do",
                  approval="API 키는 이메일 발급, 데이터셋마다 이용 신청 승인", samples=[]),
    "seoul": dict(name="서울 열린데이터광장", category=KR, auth=["api_key"], key_label="인증키",
                  description="서울시 교통, 환경, 인구, 상권, 문화 등 공공데이터(파일·OpenAPI).",
                  topics=["서울", "서울시", "seoul", "열린데이터광장", "따릉이", "지하철", "버스", "생활인구", "서울 상권"],
                  docs_url="https://data.seoul.go.kr/together/guide/useGuide.do",
                  signup_url="https://data.seoul.go.kr/together/mypage/actkeyMain.do", approval="로그인 후 즉시", samples=[]),
}


def key_steps(src: dict) -> list[str]:
    """Numbered steps to get a source's key, in the provider's own words where its entry has them."""
    label = src.get("key_label") or "인증키"
    if src.get("user_label"):
        label = f"{src['user_label']}와 {label}"
    return src.get("steps") or [f"'키 발급받기'로 {src['name']} 페이지를 열고 회원가입이나 로그인을 해요.",
                                f"안내에 따라 신청하고 {label}을(를) 받아요.", "받은 값을 복사해 아래 칸에 붙여 넣어요."]
