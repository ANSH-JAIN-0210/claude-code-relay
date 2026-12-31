import unittest
from cart import total

class CartTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total([2, 3]), 5)
