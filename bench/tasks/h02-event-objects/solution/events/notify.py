class Notifier:
    def __init__(self):
        self.messages = []

    def attach(self, bus):
        bus.subscribe("order.placed", self._on_order)
        bus.subscribe("payment.charged", self._on_charge)

    def _on_order(self, event):
        self.messages.append(f"order {event.payload['id']} placed")

    def _on_charge(self, event):
        self.messages.append(f"charged {event.payload['amount']} for {event.payload['id']}")
