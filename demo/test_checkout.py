import unittest

from checkout import shipping


class ShippingTest(unittest.TestCase):
    def test_standard_delivery(self):
        self.assertEqual(shipping(20), 5)

    def test_free_delivery(self):
        self.assertEqual(shipping(50), 0)
