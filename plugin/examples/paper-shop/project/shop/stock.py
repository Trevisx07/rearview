"""Says what has to be ordered again."""


def low_stock(stock: dict[str, int], minimum: int = 5) -> list[str]:
    return [name for name, count in stock.items() if count < minimum]


def reserve(stock: dict[str, int], name: str, quantity: int) -> dict[str, int]:
    return {**stock, name: stock[name] - quantity}
