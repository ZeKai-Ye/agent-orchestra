from dataclasses import dataclass, field


@dataclass(frozen=True)
class Event:
    name: str
    payload: dict = field(default_factory=dict)


class Bus:
    def __init__(self):
        self._subs = {}

    def subscribe(self, topic, handler):
        self._subs.setdefault(topic, []).append(handler)

    def publish(self, name, payload=None):
        event = Event(name, {} if payload is None else payload)
        handlers = list(self._subs.get(name, []))
        if name != "*":
            handlers += self._subs.get("*", [])
        first_error = None
        for handler in handlers:
            try:
                handler(event)
            except Exception as exc:  # noqa: BLE001
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error
        return len(handlers)
