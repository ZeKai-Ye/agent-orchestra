class Bus:
    def __init__(self):
        self._subs = {}

    def subscribe(self, topic, handler):
        self._subs.setdefault(topic, []).append(handler)

    def publish(self, name, payload):
        for handler in self._subs.get(name, []):
            handler(payload)
