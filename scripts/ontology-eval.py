"""Ontology extraction score (ADR-0019 §4): rule-based proposals against three self-made answer keys. No AI, DB or S3.

  cd apps/api-server && APP_ENV=development PG_APP_PASSWORD=unused PYTHONPATH=. uv run python ../../scripts/ontology-eval.py [-v]
The answer keys say what a person in that business would define, including things data alone cannot show (an order of
two dates, a minimum quantity of 1), and were written before the extraction code. "clinic" and "factory" were not
looked at while its rules were adjusted. Three small sets by the people who wrote the extractor are weak evidence:
quote these numbers only with that sentence.

Matching. object: dataset. key: the exact column set, on objects the answer has. link: both datasets and the column
pairs, in either direction. rule: object, kind and column(s); the bound itself is not compared, so 'strict' also
asks for the same allowed values and the same limits.
"""
import random
import sys
import tempfile
import uuid
from datetime import date, timedelta

R = random.Random(42)


def day(lo: int = 0, hi: int = 360) -> date:
    return date(2026, 1, 1) + timedelta(days=R.randrange(lo, hi))


def shop():
    """Online shop: English column names, integer ids."""
    grades = [{"grade": g, "discount_rate": d} for g, d in (("일반", 0.0), ("실버", 0.03), ("골드", 0.05), ("VIP", 0.1))]
    customers = [{"customer_id": 1000 + i, "name": R.choice("김이박최정") + R.choice(["민수", "지우", "서연", "하준"]),
                  "email": f"u{i}@example.com", "phone": f"010-{R.randrange(1000, 9999)}-{R.randrange(1000, 9999)}",
                  "grade": R.choice(grades)["grade"], "joined_at": str(day()), "referrer_id": R.choice([None, None, 1000 + R.randrange(300)])}
                 for i in range(300)]
    products = [{"id": i + 1, "product_name": f"상품 {i + 1}", "category": R.choice(["의류", "신발", "가방", "잡화"]),
                 "unit_price": R.randrange(5, 300) * 1000, "stock_qty": R.randrange(0, 500)} for i in range(80)]
    orders, items, payments = [], [], []
    for i in range(900):
        o, d = 50000 + i, day()
        st = R.choice(["paid", "shipped", "delivered", "cancelled"])
        total = 0
        for n in range(R.randrange(1, 4)):
            p, q = R.choice(products), R.randrange(1, 6)
            total += p["unit_price"] * q
            items.append({"order_id": o, "line_no": n + 1, "product_id": p["id"], "qty": q, "price": p["unit_price"]})
        orders.append({"order_id": o, "customer_id": R.choice(customers)["customer_id"], "order_date": str(d),
                       "shipped_date": str(d + timedelta(days=R.randrange(1, 5))) if st in ("shipped", "delivered") else None,
                       "status": st, "total_amount": total, "memo": R.choice([None, None, "문 앞에 놓아 주세요"])})
        if st != "cancelled" or i % 3:
            payments.append({"payment_id": f"PAY{i:06d}", "order_id": o, "method": R.choice(["card", "bank", "kakao"]),
                             "amount": total, "paid_at": f"{d}T10:{i % 60:02d}:00"})
    data = {"customer_grades": grades, "customers": customers, "products": products, "orders": orders, "order_items": items,
            "payments": payments}
    req = {"customers": ["name", "email", "grade", "joined_at"], "products": ["product_name", "category", "unit_price"],
           "orders": ["customer_id", "order_date", "status", "total_amount"], "order_items": ["product_id", "qty", "price"],
           "payments": ["order_id", "method", "amount", "paid_at"], "customer_grades": ["discount_rate"]}
    return data, {
        "keys": {"customer_grades": ["grade"], "customers": ["customer_id"], "products": ["id"], "orders": ["order_id"],
                 "order_items": ["order_id", "line_no"], "payments": ["payment_id"]},
        "links": [("customers", ["grade"], "customer_grades", ["grade"]), ("customers", ["referrer_id"], "customers", ["customer_id"]),
                  ("orders", ["customer_id"], "customers", ["customer_id"]), ("order_items", ["order_id"], "orders", ["order_id"]),
                  ("order_items", ["product_id"], "products", ["id"]), ("payments", ["order_id"], "orders", ["order_id"])],
        "rules": [(t, "required", c, None) for t, cs in req.items() for c in cs] + [
            ("orders", "allowed", "status", {"paid", "shipped", "delivered", "cancelled"}),
            ("payments", "allowed", "method", {"card", "bank", "kakao"}),
            ("products", "allowed", "category", {"의류", "신발", "가방", "잡화"}),
            ("products", "range", "unit_price", (0, None)), ("products", "range", "stock_qty", (0, None)),
            ("orders", "range", "total_amount", (0, None)), ("order_items", "range", "qty", (1, None)),
            ("order_items", "range", "price", (0, None)), ("payments", "range", "amount", (0, None)),
            ("customer_grades", "range", "discount_rate", (0, 1)),
            ("orders", "compare", "shipped_date>=order_date", None)]}


def clinic():
    """Clinic bookings: Korean column names, code-like string ids."""
    depts = [{"진료과코드": c, "진료과명": n, "층": f} for c, n, f in (("IM", "내과", 2), ("OS", "정형외과", 3), ("DM", "피부과", 3), ("PD", "소아과", 4))]
    docs = [{"의사번호": f"D{i:03d}", "의사명": R.choice("김이박최정") + "의사", "진료과코드": R.choice(depts)["진료과코드"],
             "입사일": str(day())} for i in range(14)]
    pats = [{"환자번호": f"P{i:05d}", "환자명": R.choice("강조윤장임") + R.choice(["민수", "지우", "서연"]), "성별": R.choice(["남", "여"]),
             "생년월일": str(date(1950, 1, 1) + timedelta(days=R.randrange(25000))), "연락처": R.choice([None, "010-1234-5678", "010-2222-3333"]),
             "담당의": R.choice(docs)["의사번호"]} for i in range(400)]
    visits, bills, rx = [], [], []
    drugs = [{"약품코드": f"M{i:04d}", "약품명": f"약품{i}", "단위": R.choice(["정", "캡슐", "ml"])} for i in range(60)]
    for i in range(1200):
        v, s = f"V{i:07d}", R.choice(["예약", "완료", "취소"])
        visits.append({"예약번호": v, "환자번호": R.choice(pats)["환자번호"], "의사번호": R.choice(docs)["의사번호"], "예약일시": f"{day()}T{9 + i % 8:02d}:00:00",
                       "예약상태": s, "증상": R.choice([None, "기침", "발열", "통증", "가려움"])})
        if s == "완료":
            fee = R.randrange(5, 80) * 1000
            bills.append({"예약번호": v, "진료비": fee, "본인부담금": round(fee * 0.3), "수납여부": R.choice(["Y", "N"])})
            for d in R.sample(drugs, R.randrange(0, 3)):
                rx.append({"예약번호": v, "약품코드": d["약품코드"], "수량": R.randrange(1, 30), "투약일수": R.randrange(1, 14)})
    data = {"진료과": depts, "의사": docs, "환자": pats, "예약": visits, "수납": bills, "처방": rx, "약품": drugs}
    req = {"진료과": ["진료과명"], "의사": ["의사명", "진료과코드"], "환자": ["환자명", "생년월일"], "예약": ["환자번호", "의사번호", "예약일시", "예약상태"],
           "수납": ["진료비", "본인부담금", "수납여부"], "처방": ["수량", "투약일수"], "약품": ["약품명", "단위"]}
    return data, {
        "keys": {"진료과": ["진료과코드"], "의사": ["의사번호"], "환자": ["환자번호"], "예약": ["예약번호"], "수납": ["예약번호"],
                 "처방": ["예약번호", "약품코드"], "약품": ["약품코드"]},
        "links": [("의사", ["진료과코드"], "진료과", ["진료과코드"]), ("환자", ["담당의"], "의사", ["의사번호"]), ("예약", ["환자번호"], "환자", ["환자번호"]),
                  ("예약", ["의사번호"], "의사", ["의사번호"]), ("수납", ["예약번호"], "예약", ["예약번호"]), ("처방", ["예약번호"], "예약", ["예약번호"]),
                  ("처방", ["약품코드"], "약품", ["약품코드"])],
        "rules": [(t, "required", c, None) for t, cs in req.items() for c in cs] + [
            ("예약", "allowed", "예약상태", {"예약", "완료", "취소"}), ("환자", "allowed", "성별", {"남", "여"}),
            ("수납", "allowed", "수납여부", {"Y", "N"}), ("약품", "allowed", "단위", {"정", "캡슐", "ml"}),
            ("수납", "range", "진료비", (0, None)), ("수납", "range", "본인부담금", (0, None)), ("처방", "range", "수량", (1, None)),
            ("처방", "range", "투약일수", (1, None)), ("수납", "compare", "본인부담금<=진료비", None)]}


def factory():
    """Factory equipment and quality: abbreviated upper-case names as in Korean in-house systems."""
    lines = [{"LINE_CD": f"L{i}", "LINE_NM": f"{i}라인", "USE_YN": "Y" if i < 5 else "N"} for i in range(1, 6)]
    emps = [{"EMP_NO": f"E{i:04d}", "EMP_NM": R.choice("김이박최정") + "기사", "MGR_EMP_NO": None if i < 4 else f"E{R.randrange(4):04d}",
             "HIRE_DT": str(day())} for i in range(70)]
    eqps = [{"EQP_ID": f"EQ-{i:03d}", "EQP_NM": f"설비{i}", "LINE_CD": R.choice(lines)["LINE_CD"], "INST_DT": str(day()),
             "EQP_STAT": R.choice(["RUN", "STOP", "PM"]), "CHRG_EMP": R.choice(emps)["EMP_NO"]} for i in range(45)]
    items = [{"ITEM_CD": f"IT{i:04d}", "ITEM_NM": f"품목{i}", "SPEC_LSL": 9.5, "SPEC_USL": 10.5} for i in range(30)]
    lots, insp, logs = [], [], []
    for i in range(500):
        q = R.randrange(50, 500)
        lots.append({"LOT_NO": f"26{i:06d}A", "ITEM_CD": R.choice(items)["ITEM_CD"], "EQP_ID": R.choice(eqps)["EQP_ID"], "PROD_DT": str(day()),
                     "PLAN_QTY": q, "PROD_QTY": q - R.randrange(0, 20), "RMK": R.choice([None, None, "재작업"])})
        for s in range(1, 4):
            insp.append({"LOT_NO": lots[-1]["LOT_NO"], "INSP_SEQ": s, "INSP_VAL": round(R.gauss(10, 0.2), 3), "JUDGE": R.choice(["OK", "OK", "NG"]),
                         "INSP_EMP_NO": R.choice(emps)["EMP_NO"]})
    for e in eqps:
        for k in range(12):
            logs.append({"EQP_ID": e["EQP_ID"], "LOG_DT": f"2026-05-{k + 1:02d}", "DOWN_MIN": R.randrange(0, 240), "TEMP": round(R.gauss(20, 15), 1)})
    data = {"LINE_MST": lines, "EMP_MST": emps, "EQP_MST": eqps, "ITEM_MST": items, "LOT_INFO": lots, "INSP_RSLT": insp, "EQP_DOWN_HIST": logs}
    req = {"LINE_MST": ["LINE_NM", "USE_YN"], "EMP_MST": ["EMP_NM"], "EQP_MST": ["EQP_NM", "LINE_CD", "EQP_STAT"], "ITEM_MST": ["ITEM_NM", "SPEC_LSL", "SPEC_USL"],
           "LOT_INFO": ["ITEM_CD", "EQP_ID", "PROD_DT", "PLAN_QTY"], "INSP_RSLT": ["INSP_VAL", "JUDGE"], "EQP_DOWN_HIST": ["DOWN_MIN"]}
    return data, {
        "keys": {"LINE_MST": ["LINE_CD"], "EMP_MST": ["EMP_NO"], "EQP_MST": ["EQP_ID"], "ITEM_MST": ["ITEM_CD"], "LOT_INFO": ["LOT_NO"],
                 "INSP_RSLT": ["LOT_NO", "INSP_SEQ"], "EQP_DOWN_HIST": ["EQP_ID", "LOG_DT"]},
        "links": [("EMP_MST", ["MGR_EMP_NO"], "EMP_MST", ["EMP_NO"]), ("EQP_MST", ["LINE_CD"], "LINE_MST", ["LINE_CD"]),
                  ("EQP_MST", ["CHRG_EMP"], "EMP_MST", ["EMP_NO"]), ("LOT_INFO", ["ITEM_CD"], "ITEM_MST", ["ITEM_CD"]),
                  ("LOT_INFO", ["EQP_ID"], "EQP_MST", ["EQP_ID"]), ("INSP_RSLT", ["LOT_NO"], "LOT_INFO", ["LOT_NO"]),
                  ("INSP_RSLT", ["INSP_EMP_NO"], "EMP_MST", ["EMP_NO"]), ("EQP_DOWN_HIST", ["EQP_ID"], "EQP_MST", ["EQP_ID"])],
        "rules": [(t, "required", c, None) for t, cs in req.items() for c in cs] + [
            ("LINE_MST", "allowed", "USE_YN", {"Y", "N"}), ("EQP_MST", "allowed", "EQP_STAT", {"RUN", "STOP", "PM"}),
            ("INSP_RSLT", "allowed", "JUDGE", {"OK", "NG"}), ("LOT_INFO", "range", "PLAN_QTY", (0, None)),
            ("LOT_INFO", "range", "PROD_QTY", (0, None)), ("EQP_DOWN_HIST", "range", "DOWN_MIN", (0, 1440)),
            ("LOT_INFO", "compare", "PROD_QTY<=PLAN_QTY", None), ("ITEM_MST", "compare", "SPEC_LSL<=SPEC_USL", None)]}


def propose(data: dict, folder: str):
    """The product's own rule step over these tables: (object proposals, link proposals), names mapped back to datasets."""
    import json

    from udcp import objindex, ontology_extract as ox, profile
    sources = []
    for name, rows in data.items():
        fields, _, _ = profile.analyze(rows)
        path = f"{folder}/{len(sources)}.db"
        objindex.build((json.dumps(r, ensure_ascii=False) for r in rows), [f["name"] for f in fields], path)
        sources.append(ox.Source(uuid.uuid4(), name, uuid.uuid4(), fields, len(rows), False, path))
    return ox.by_rules(sources), {s.dataset_id: s.name for s in sources}


def score(data: dict, answer: dict, verbose: bool, folder: str) -> dict:
    items, names = propose(data, folder)
    objs = [i["proposed"] for i in items if i["kind"] == "object"]
    by_id = {str(o["id"]): names[uuid.UUID(str(o["dataset_id"]))] for o in objs}
    got = {"objects": {names[uuid.UUID(str(o["dataset_id"]))] for o in objs},
           "keys": {(names[uuid.UUID(str(o["dataset_id"]))], frozenset(o["key"])) for o in objs},
           "links": set(), "rules": set(), "rules (strict)": set()}
    want = {"objects": set(answer["keys"]), "keys": {(t, frozenset(k)) for t, k in answer["keys"].items()}, "links": set(),
            "rules": {(t, k, c) for t, k, c, _ in answer["rules"]},
            "rules (strict)": {(t, k, c, frozenset(b) if isinstance(b, set) else b) for t, k, c, b in answer["rules"]}}

    def link(a, ac, b, bc):
        return tuple(sorted([(a, tuple(ac)), (b, tuple(bc))]))
    want["links"] = {link(*x) for x in answer["links"]}
    for i in items:
        if i["kind"] == "link":
            p = i["proposed"]
            got["links"].add(link(by_id[str(p["from_id"])], [c["from_column"] for c in p["on"]], by_id[str(p["to_id"])],
                                  [c["to_column"] for c in p["on"]]))
    for o in objs:
        t, col = names[uuid.UUID(str(o["dataset_id"]))], {p["api_name"]: p["source_column"] for p in o["properties"]}
        for r in o["rules"]:
            c = col[r["property"]]
            bound = frozenset(r["values"]) if r["kind"] == "allowed" else (r.get("min"), r.get("max")) if r["kind"] == "range" else None
            got["rules"].add((t, r["kind"], c))
            got["rules (strict)"].add((t, r["kind"], c, bound))
    out = {}
    for k in got:
        hit = got[k] & want[k]
        out[k] = (len(hit), len(got[k]), len(want[k]))
        if verbose and k != "rules (strict)":
            for x in sorted(map(str, got[k] - want[k])):
                print(f"    {k} 틀림 {x}")
            for x in sorted(map(str, want[k] - got[k])):
                print(f"    {k} 놓침 {x}")
    return out


def main() -> None:
    total: dict = {}
    print(f"{'set':<9}{'kind':<16}{'hit':>4}{'proposed':>10}{'answer':>8}{'precision':>11}{'recall':>8}")

    def show(name, k, h, g, w):
        print(f"{name:<9}{k:<16}{h:>4}{g:>10}{w:>8}{h / g if g else 0:>11.2f}{h / w if w else 0:>8.2f}")
    for make in (shop, clinic, factory):
        with tempfile.TemporaryDirectory() as d:
            for k, v in score(*make(), "-v" in sys.argv, d).items():
                show(make.__name__, k, *v)
                total[k] = tuple(map(sum, zip(total.get(k, (0, 0, 0)), v)))
    for k, v in total.items():
        show("all", k, *v)


if __name__ == "__main__":
    main()
