import unittest

from checkout import shipping


class ShippingTest(unittest.TestCase):
    def test_standard_delivery(self):
        self.assertEqual(shipping(20), 5)

    def test_free_delivery(self):
        self.assertEqual(shipping(50), 0)

    def test_express_delivery(self):
        self.assertEqual(shipping(50, express=True), 12)

    def test_insured_express(self):
        self.assertEqual(shipping(50, express=True, insured=True), 15)

    def test_free_signature(self):
        self.assertEqual(shipping(300, signature=True), 0)

    def test_gift_wrapping(self):
        self.assertEqual(shipping(20, gift=True), 7)

    def test_signed_weekend_delivery(self):
        self.assertEqual(shipping(250, express=True, weekend=True, insured=True, signature=True), 18)

    def test_pickup_excludes_delivery_signature(self):
        with self.assertRaisesRegex(ValueError, "signature"):
            shipping(20, pickup=True, signature=True)

    def test_pickup_excludes_insurance(self):
        with self.assertRaisesRegex(ValueError, "insurance"):
            shipping(20, pickup=True, insured=True)

    def test_negative_subtotal(self):
        with self.assertRaisesRegex(ValueError, "Negative subtotal"):
            shipping(-1)

    def test_weekend_delivery(self):
        self.assertEqual(shipping(50, express=True, weekend=True), 18)

    def test_weekend_pickup(self):
        with self.assertRaisesRegex(ValueError, "Pickup is unavailable"):
            shipping(20, pickup=True, weekend=True)

    def test_weekend_requires_express(self):
        with self.assertRaisesRegex(ValueError, "requires express"):
            shipping(50, weekend=True)

    def test_free_weekday_express(self):
        self.assertEqual(shipping(100, express=True), 0)

    def test_pickup_is_free(self):
        self.assertEqual(shipping(20, pickup=True), 0)

    def test_pickup_excludes_express_delivery(self):
        with self.assertRaises(ValueError):
            shipping(20, pickup=True, express=True)
