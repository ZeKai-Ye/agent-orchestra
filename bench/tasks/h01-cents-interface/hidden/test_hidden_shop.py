import unittest
from shop.catalog import Catalog
from shop.cart import Cart
from shop import invoice


def make():
    catalog = Catalog()
    catalog.add("A", "0.10")
    catalog.add("B", "19.99")
    catalog.add("C", "5")
    return catalog


class HiddenShop(unittest.TestCase):
    def test_price_type(self):
        catalog = make()
        self.assertEqual(catalog.price_of("B"), 1999)
        self.assertIsInstance(catalog.price_of("C"), int)
        self.assertEqual(catalog.price_of("C"), 500)

    def test_bad_prices(self):
        catalog = Catalog()
        for bad in ["1.999", "-1", "abc"]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    catalog.add("X", bad)
        with self.assertRaises(KeyError):
            catalog.price_of("missing")

    def test_total_exact(self):
        cart = Cart(make())
        for _ in range(3):
            cart.add("A")
        cart.add("B", 2)
        self.assertEqual(cart.total(), 30 + 3998)
        self.assertIsInstance(cart.total(), int)
        with self.assertRaises(ValueError):
            cart.add("A", 0)

    def test_invoice(self):
        catalog = make()
        catalog.add("D", "1234.50")
        cart = Cart(catalog)
        cart.add("A", 3)
        cart.add("D")
        cart.add("A")
        self.assertEqual(invoice.render(cart).splitlines(), ["A x4 $0.40", "D x1 $1,234.50", "TOTAL $1,234.90"])
