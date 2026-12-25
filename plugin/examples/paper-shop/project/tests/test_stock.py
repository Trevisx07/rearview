from shop.stock import low_stock, reserve


def test_low_stock() -> None:
    assert low_stock({"eraser": 2, "pencil-hb": 9}) == ["eraser"]


def test_reserve() -> None:
    assert reserve({"eraser": 2}, "eraser", 1) == {"eraser": 1}
