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


from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from django.db import connection, close_old_connections, connections
from django.test import TransactionTestCase


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locking")
class ConcurrentStockAdjustmentTests(TransactionTestCase):
    def test_two_competing_exits_cannot_overdraw(self):
        category = Category.objects.create(name="Concurrency")
        product = Product.objects.create(
            name="Concurrent product", sku="CONCURRENT-1",
            category=category, price="10.00", stock=10,
        )
        barrier = Barrier(2, timeout=10)

        def withdraw():
            close_old_connections()
            try:
                barrier.wait()
                adjust_product_stock(product.pk, -7, None)
                return "success"
            except ValidationError:
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: withdraw(), range(2)))
        self.assertCountEqual(results, ["success", "rejected"])
        product.refresh_from_db()
        self.assertEqual(product.stock, 3)
        self.assertEqual(
            list(StockMovement.objects.filter(product=product).values_list(
                "movement_type", "quantity"
            )), [("OUT", 7)]
        )


from django.contrib.auth.models import Group, User
from rest_framework.test import APIClient
from inventory.models import InventoryMovement


class LegacyInventoryAPITests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username="legacy-test")
        user.groups.add(Group.objects.get_or_create(name="Staff")[0])
        self.client = APIClient()
        self.client.force_authenticate(user)
        self.product = Product.objects.create(
            name="Legacy product", sku="LEGACY-ATOMIC",
            category=Category.objects.create(name="Legacy"),
            price="10.00", stock=10,
        )

    def test_legacy_exit_updates_stock_once(self):
        response = self.client.post("/api/inventory-movements/", {
            "product": self.product.pk, "movement_type": "OUT", "quantity": 7,
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 3)
        self.assertEqual(InventoryMovement.objects.filter(product=self.product).count(), 1)

    def test_legacy_overdraw_preserves_stock(self):
        response = self.client.post("/api/inventory-movements/", {
            "product": self.product.pk, "movement_type": "OUT", "quantity": 11,
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        self.assertFalse(InventoryMovement.objects.filter(product=self.product).exists())


from django.contrib.admin import AdminSite
from django.test import RequestFactory
from inventory.admin import InventoryMovementAdmin
from products.admin import ProductAdmin


class InventoryAdminRestrictionTests(TestCase):
    def test_even_superuser_cannot_mutate_legacy_movements(self):
        request = RequestFactory().get("/admin/")
        request.user = User.objects.create_superuser(username="inventory-admin")
        model_admin = InventoryMovementAdmin(InventoryMovement, AdminSite())
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))
        self.assertTrue(model_admin.has_view_permission(request))

    def test_product_stock_is_readonly(self):
        request = RequestFactory().get("/admin/")
        request.user = User.objects.create_superuser(username="product-admin")
        model_admin = ProductAdmin(Product, AdminSite())
        self.assertIn("stock", model_admin.get_readonly_fields(request))


    def test_admin_cannot_delete_legacy_movement_via_api(self):
        user = User.objects.create_user(username="history-admin")
        user.groups.add(Group.objects.get_or_create(name="Admin")[0])
        product = Product.objects.create(
            name="History product", sku="HISTORY-LOCK",
            category=Category.objects.create(name="History"),
            price="10.00", stock=10,
        )
        movement = InventoryMovement.objects.create(
            product=product, movement_type="OUT", quantity=2, user=user,
        )
        client = APIClient()
        client.force_authenticate(user)
        response = client.delete(f"/api/inventory-movements/{movement.pk}/")
        self.assertEqual(response.status_code, 403)
        self.assertTrue(InventoryMovement.objects.filter(pk=movement.pk).exists())
        product.refresh_from_db()
        self.assertEqual(product.stock, 8)


class ProtectedHistoryTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username="protected-admin")
        user.groups.add(Group.objects.get_or_create(name="Admin")[0])
        self.client = APIClient()
        self.client.force_authenticate(user)
        self.category = Category.objects.create(name="Protected")
        self.product = Product.objects.create(
            name="Protected product", sku="PROTECTED-1",
            category=self.category, price="10.00", stock=10,
        )

    def test_product_with_stock_history_cannot_be_deleted(self):
        adjust_product_stock(self.product.pk, -2, None)
        response = self.client.delete(f"/api/products/{self.product.pk}/")
        self.assertEqual(response.status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 8)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)

    def test_product_with_legacy_history_cannot_be_deleted(self):
        InventoryMovement.objects.create(
            product=self.product, movement_type="OUT", quantity=2,
        )
        response = self.client.delete(f"/api/products/{self.product.pk}/")
        self.assertEqual(response.status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 8)
        self.assertEqual(InventoryMovement.objects.filter(product=self.product).count(), 1)

    def test_category_with_products_cannot_be_deleted(self):
        response = self.client.delete(f"/api/categories/{self.category.pk}/")
        self.assertEqual(response.status_code, 400)
        self.assertTrue(Category.objects.filter(pk=self.category.pk).exists())
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())

    def test_product_without_history_can_be_deleted(self):
        response = self.client.delete(f"/api/products/{self.product.pk}/")
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Product.objects.filter(pk=self.product.pk).exists())


    def test_stale_stock_update_is_rejected(self):
        adjust_product_stock(self.product.pk, -2, None)
        response = self.client.patch(f"/api/products/{self.product.pk}/",
                                     {"price": "12.00", "stock": 10}, format="json")
        self.assertEqual(response.status_code, 400)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 8)
        self.assertEqual(str(self.product.price), "10.00")
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)

    def test_commercial_edit_preserves_stock(self):
        adjust_product_stock(self.product.pk, -2, None)
        response = self.client.patch(f"/api/products/{self.product.pk}/",
                                     {"price": "12.00"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 8)
        self.assertEqual(str(self.product.price), "12.00")
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)

    def test_unchanged_stock_is_accepted_for_older_clients(self):
        response = self.client.patch(f"/api/products/{self.product.pk}/",
                                     {"stock": 10, "price": "12.00"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(StockMovement.objects.filter(product=self.product).exists())


class SharedInventoryServiceTests(TestCase):
    def setUp(self):
        self.product = Product.objects.create(
            name="Shared inventory", sku="SHARED-1",
            category=Category.objects.create(name="Shared"),
            price="10.00", stock=10,
        )

    def test_mixed_writers_apply_each_delta_once(self):
        from services.inventory_service import create_legacy_movement
        create_legacy_movement(self.product.pk, "OUT", 4, None)
        adjust_product_stock(self.product.pk, 2, None)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 8)
        self.assertEqual(InventoryMovement.objects.filter(product=self.product).count(), 1)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)

    def test_outer_transaction_rolls_back_both_writers(self):
        from django.db import transaction
        from services.inventory_service import create_legacy_movement
        with self.assertRaises(ValidationError):
            with transaction.atomic():
                create_legacy_movement(self.product.pk, "OUT", 4, None)
                adjust_product_stock(self.product.pk, -7, None)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        self.assertFalse(InventoryMovement.objects.filter(product=self.product).exists())
        self.assertFalse(StockMovement.objects.filter(product=self.product).exists())

    def test_invalid_legacy_service_arguments(self):
        from services.inventory_service import create_legacy_movement
        for kind, quantity in (("BAD", 1), ("IN", 0), ("OUT", -1), ("IN", True)):
            with self.subTest(kind=kind, quantity=quantity), self.assertRaises(ValidationError):
                create_legacy_movement(self.product.pk, kind, quantity, None)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 10)
        self.assertFalse(InventoryMovement.objects.filter(product=self.product).exists())
