class Notifier:
    def __init__(self):
        self.messages = []

    def attach(self, bus):
        bus.subscribe("order.placed", lambda p: self.messages.append(f"order {p['id']} placed"))
        bus.subscribe("payment.charged", lambda p: self.messages.append(f"charged {p['amount']} for {p['id']}"))
