class Cart:
    def __init__(self, catalog):
        self.catalog = catalog
        self.lines = {}

    def add(self, sku, qty=1):
        self.lines[sku] = self.lines.get(sku, 0) + qty

    def total(self):
        return sum(self.catalog.price_of(sku) * qty for sku, qty in self.lines.items())
