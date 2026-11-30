import json

from .models import Item


def dumps(items):
    return json.dumps(
        [{"sku": i.sku, "name": i.name, "quantity": i.quantity, "unit_price": i.unit_price} for i in items]
    )


def loads(text):
    out = []
    for row in json.loads(text):
        quantity = row["quantity"] if "quantity" in row else row["qty"]
        out.append(Item(row["sku"], row["name"], quantity, row["unit_price"]))
    return out
