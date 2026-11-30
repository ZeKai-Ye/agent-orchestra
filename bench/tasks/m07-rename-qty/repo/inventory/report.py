def stock_value(items):
    return sum(item.qty * item.unit_price for item in items)


def low_stock(items, threshold):
    return [item.sku for item in items if item.qty < threshold]
