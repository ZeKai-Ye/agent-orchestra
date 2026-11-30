def place_order(bus, order_id, items):
    bus.publish("order.placed", {"id": order_id, "items": list(items)})
    return order_id
