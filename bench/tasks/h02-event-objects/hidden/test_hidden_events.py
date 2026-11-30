import unittest
from events.bus import Bus, Event
from events.billing import charge
from events.notify import Notifier
from events.orders import place_order


class HiddenEvents(unittest.TestCase):
    def test_event_immutable(self):
        event = Event("a", {"x": 1})
        with self.assertRaises(Exception):
            event.name = "b"

    def test_wildcard_order_and_count(self):
        bus = Bus()
        calls = []
        bus.subscribe("*", lambda e: calls.append(("star", e.name)))
        bus.subscribe("t", lambda e: calls.append(("t", e.name)))
        self.assertEqual(bus.publish("t"), 2)
        self.assertEqual(calls, [("t", "t"), ("star", "t")])
        self.assertEqual(bus.publish("other", {"k": 1}), 1)

    def test_default_payload(self):
        bus = Bus()
        got = []
        bus.subscribe("t", lambda e: got.append(e.payload))
        bus.publish("t")
        self.assertEqual(got, [{}])

    def test_error_isolation(self):
        bus = Bus()
        ran = []

        def bad(event):
            raise RuntimeError("boom")

        bus.subscribe("t", bad)
        bus.subscribe("t", lambda e: ran.append(1))
        with self.assertRaises(RuntimeError):
            bus.publish("t")
        self.assertEqual(ran, [1])

    def test_end_to_end(self):
        bus = Bus()
        notifier = Notifier()
        notifier.attach(bus)
        place_order(bus, "o7", ["x"])
        charge(bus, "o7", 1250)
        self.assertEqual(notifier.messages, ["order o7 placed", "charged 1250 for o7"])
