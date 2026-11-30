import json
import unittest
from inventory.models import Item
from inventory import report, storage


class HiddenInventory(unittest.TestCase):
    def test_json_key(self):
        text = storage.dumps([Item("A1", "bolt", 5, 20)])
        row = json.loads(text)[0]
        self.assertIn("quantity", row)
        self.assertNotIn("qty", row)

    def test_roundtrip(self):
        items = [Item("A1", "bolt", 5, 20), Item("B2", "nut", 0, 10)]
        back = storage.loads(storage.dumps(items))
        self.assertEqual([(i.sku, i.quantity) for i in back], [("A1", 5), ("B2", 0)])

    def test_legacy_file(self):
        legacy = json.dumps([{"sku": "C3", "name": "washer", "qty": 7, "unit_price": 3}])
        item = storage.loads(legacy)[0]
        self.assertEqual(item.quantity, 7)

    def test_qty_alias_read_only(self):
        item = Item("A1", "bolt", 5, 20)
        self.assertEqual(item.qty, 5)
        with self.assertRaises(AttributeError):
            item.qty = 3

    def test_low_stock(self):
        items = [Item("A1", "bolt", 5, 20), Item("B2", "nut", 1, 10)]
        self.assertEqual(report.low_stock(items, 2), ["B2"])
