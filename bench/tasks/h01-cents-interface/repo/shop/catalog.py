class Catalog:
    def __init__(self):
        self._prices = {}

    def add(self, sku, price):
        self._prices[sku] = float(price)

    def price_of(self, sku):
        return self._prices[sku]
