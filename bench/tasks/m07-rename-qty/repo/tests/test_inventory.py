import unittest
from inventory.models import Item
from inventory import report


class InventoryTest(unittest.TestCase):
    def test_new_field(self):
        item = Item("A1", "bolt", quantity=5, unit_price=20)
        self.assertEqual(item.quantity, 5)

    def test_report(self):
        items = [Item("A1", "bolt", 5, 20), Item("B2", "nut", 1, 10)]
        self.assertEqual(report.stock_value(items), 110)
