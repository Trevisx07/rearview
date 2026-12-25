from shop.pricing import line_total, load_prices, order_total


def test_line_total() -> None:
    assert line_total(2.0, 3) == 6.0


def test_small_orders_pay_shipping() -> None:
    assert order_total([("eraser", 1)], {"eraser": 1.0}) == 4.9


def test_every_price_is_positive() -> None:
    assert all(price > 0 for price in load_prices().values())
