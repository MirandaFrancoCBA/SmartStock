from django.db.models import Sum, F
from products.models import Product, StockMovement
from django.db import transaction
from django.core.exceptions import ValidationError
import logging


def get_inventory_value():

    logger.info("Calculating total inventory value")
    result = Product.objects.aggregate(
        total=Sum(F("price") * F("stock"))
    )

    logger.info(f"Inventory value calculated: {result['total']}")
    return {
        "total_inventory_value": result["total"]
    }


def get_low_stock_products(threshold=None):

    try:

        if threshold is None:
            logger.info("Fetching products at or below their configured minimum stock")
            products = Product.objects.filter(stock__lte=F("min_stock"))
        else:
            logger.info(f"Fetching products with stock <= {threshold}")
            products = Product.objects.filter(stock__lte=threshold)

        data = [
            {
                "id": p.id,
                "name": p.name,
                "stock": p.stock
            }
            for p in products
        ]

        logger.info(f"{len(data)} low stock products found")

        return data

    except Exception as e:

        logger.error(f"Error fetching low stock products: {e}")

        raise


def get_top_products(limit=5):

    try:

        logger.info(f"Fetching top {limit} products by stock")

        products = Product.objects.order_by("-stock")[:limit]

        data = [
            {
                "id": p.id,
                "name": p.name,
                "stock": p.stock
            }
            for p in products
        ]

        logger.info("Top products report generated")

        return data

    except Exception as e:

        logger.error(f"Error generating top products report: {e}")

        raise


logger = logging.getLogger("smartstock")

def lock_and_validate_stock_delta(product_id, amount):
    """Return locked product and resulting balance inside a caller-owned transaction."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Stock validation requires an active transaction.")
    if type(amount) is not int or amount == 0:
        raise ValidationError("El ajuste debe ser un entero distinto de cero.")
    product = Product.objects.select_for_update().get(pk=product_id)
    new_stock = product.stock + amount
    if new_stock < 0:
        raise ValidationError("Stock insuficiente.")
    if new_stock > 2147483647:
        raise ValidationError("El stock supera el máximo permitido.")
    return product, new_stock


@transaction.atomic
def adjust_product_stock(product_id, amount, user, notes="Ajuste manual"):
    """Apply a signed integer delta and record the actual movement atomically."""
    product, new_stock = lock_and_validate_stock_delta(product_id, amount)
    product.stock = new_stock
    product.save(update_fields=["stock"])
    StockMovement.objects.create(
        product=product, user=user, quantity=abs(amount),
        movement_type="IN" if amount > 0 else "OUT", notes=notes,
    )
    return product


@transaction.atomic
def create_legacy_movement(product_id, movement_type, quantity, user, note=""):
    """Compatibility writer; the legacy signal applies stock exactly once."""
    from inventory.models import InventoryMovement

    if movement_type not in ("IN", "OUT") or type(quantity) is not int or quantity <= 0:
        raise ValidationError("Movimiento o cantidad inválidos.")
    product, _ = lock_and_validate_stock_delta(
        product_id, quantity if movement_type == "IN" else -quantity
    )
    return InventoryMovement.objects.create(
        product=product, movement_type=movement_type, quantity=quantity,
        user=user, note=note,
    )
