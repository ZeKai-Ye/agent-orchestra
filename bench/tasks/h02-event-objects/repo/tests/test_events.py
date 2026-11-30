import unittest
from events.bus import Bus
from events.notify import Notifier
from events.orders import place_order


class EventsTest(unittest.TestCase):
    def test_handler_gets_event(self):
        bus = Bus()
        seen = []
        bus.subscribe("x", lambda event: seen.append((event.name, event.payload)))
        bus.publish("x", {"a": 1})
        self.assertEqual(seen, [("x", {"a": 1})])

    def test_notifier(self):
        bus = Bus()
        notifier = Notifier()
        notifier.attach(bus)
        place_order(bus, "o1", ["a"])
        self.assertEqual(notifier.messages, ["order o1 placed"])
