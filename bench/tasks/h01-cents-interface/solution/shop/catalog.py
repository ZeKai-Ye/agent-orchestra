import re

PRICE = re.compile(r"(\d+)(?:\.(\d{1,2}))?")


def parse_price(text) -> int:
    match = PRICE.fullmatch(str(text).strip())
    if not match:
        raise ValueError(f"not a price: {text!r}")
    dollars, cents = match.groups()
    return int(dollars) * 100 + int((cents or "0").ljust(2, "0"))


class Catalog:
    def __init__(self):
        self._prices = {}

    def add(self, sku, price):
        self._prices[sku] = parse_price(price)

    def price_of(self, sku) -> int:
        return self._prices[sku]
