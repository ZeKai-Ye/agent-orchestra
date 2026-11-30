def charge(bus, order_id, amount):
    bus.publish("payment.charged", {"id": order_id, "amount": amount})
