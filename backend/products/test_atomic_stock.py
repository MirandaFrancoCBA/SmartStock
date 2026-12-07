from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from products.models import Category, Product, StockMovement
from services.inventory_service import adjust_product_stock


class AtomicStockAdjustmentTests(TestCase):
    def setUp(self):
        category = Category.objects.create(name="Test")
        self.product = Product.objects.create(
            name="Test product", sku="ATOMIC-1", category=category,
            price="10.00", stock=10,
        )

    def test_entry_and_exit_match_history(self):
        adjust_product_stock(self.product.pk, 5, None)
        adjust_product_stock(self.product.pk, -4, None)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 11)
        self.assertCountEqual(
            StockMovement.objects.filter(product=self.product).values_list(
                "movement_type", "quantity"
            ), [("IN", 5), ("OUT", 4)]
        )

    def test_overdraw_leaves_stock_and_history_unchanged(self):
        with self.assertRaises(ValidationError):
            adjust_product_stock(self.product.pk, -15, None)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        self.assertFalse(StockMovement.objects.filter(product=self.product).exists())

    def test_invalid_amounts(self):
        for amount in (0, True, "2", 1.5, None, 2147483647):
            with self.subTest(amount=amount), self.assertRaises(ValidationError):
                adjust_product_stock(self.product.pk, amount, None)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        self.assertFalse(StockMovement.objects.filter(product=self.product).exists())

    def test_history_failure_rolls_back_stock(self):
        with patch("services.inventory_service.StockMovement.objects.create",
                   side_effect=RuntimeError("simulated failure")):
            with self.assertRaises(RuntimeError):
                adjust_product_stock(self.product.pk, -3, None)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        self.assertFalse(StockMovement.objects.filter(product=self.product).exists())
