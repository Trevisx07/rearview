"""Works out what an order costs."""

import json
from pathlib import Path

CATALOG = Path(__file__).parents[1] / "catalog"
FREE_SHIPPING_FROM = 40.0
SHIPPING = 3.9


def load_prices(folder: Path = CATALOG) -> dict[str, float]:
    return dict(json.loads((folder / "prices.json").read_text(encoding="utf-8")))


def line_total(price: float, quantity: int) -> float:
    return price * quantity


def order_total(lines: list[tuple[str, int]], prices: dict[str, float]) -> float:
    goods = sum(line_total(prices[name], quantity) for name, quantity in lines)
    return goods if goods >= FREE_SHIPPING_FROM else goods + SHIPPING
