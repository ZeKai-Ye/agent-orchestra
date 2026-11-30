import unittest
from shop.catalog import Catalog
from shop.cart import Cart


class ShopTest(unittest.TestCase):
    def test_cents(self):
        catalog = Catalog()
        catalog.add("A", "0.10")
        catalog.add("B", "0.20")
        cart = Cart(catalog)
        cart.add("A")
        cart.add("B")
        self.assertEqual(cart.total(), 30)
