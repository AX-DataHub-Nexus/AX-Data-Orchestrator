"""Built-in example data (preset "sample"): synthetic orders and customers, so a new workspace can try connect →
dataset → pipeline → agent without any outside service. Generated from a fixed seed: the same rows every time.
Names and e-mails are obviously fake (고객 001, customer001@example.com); nothing is called over the network.
"""
import json
import random
from datetime import date, timedelta

PATHS = {"/orders": "주문 200건", "/customers": "고객 50명"}
REGIONS = ["서울", "경기", "부산", "대구", "인천", "광주", "대전"]
PRODUCTS = [("무선 이어폰", 89000), ("보조 배터리", 32000), ("USB-C 케이블", 9900), ("노트북 거치대", 45000),
            ("기계식 키보드", 129000), ("모니터 암", 76000)]
STATUSES = ["paid", "paid", "paid", "shipped", "shipped", "delivered", "cancelled"]


def _customers() -> list[dict]:
    r = random.Random(7)
    start = date(2025, 1, 1)
    return [{"customer_id": f"C{i:03d}", "name": f"고객 {i:03d}", "email": f"customer{i:03d}@example.com",
             "region": r.choice(REGIONS), "tier": r.choice(["basic", "basic", "plus", "vip"]),
             "signed_up_at": str(start + timedelta(days=r.randrange(365)))} for i in range(1, 51)]


def _orders() -> list[dict]:
    r = random.Random(42)
    start = date(2026, 1, 1)
    out = []
    for i in range(1, 201):
        product, price = r.choice(PRODUCTS)
        out.append({"order_id": f"O{i:04d}", "customer_id": f"C{r.randrange(1, 51):03d}", "product": product,
                    "quantity": r.choice([1, 1, 1, 2, 3]), "unit_price": price, "status": r.choice(STATUSES),
                    "ordered_at": str(start + timedelta(days=r.randrange(300)))})
    return out


def body(path: str) -> bytes | None:
    """The JSON an HTTP source would have answered for this path, or None for an unknown path."""
    rows = {"/orders": _orders, "/customers": _customers}.get(path)
    return json.dumps({"data": rows()}, ensure_ascii=False).encode() if rows else None
