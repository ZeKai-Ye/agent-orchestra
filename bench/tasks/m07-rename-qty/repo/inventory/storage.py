import json

from .models import Item


def dumps(items):
    return json.dumps([{"sku": i.sku, "name": i.name, "qty": i.qty, "unit_price": i.unit_price} for i in items])


def loads(text):
    return [Item(row["sku"], row["name"], row["qty"], row["unit_price"]) for row in json.loads(text)]
