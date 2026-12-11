from rest_framework import viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
import logging
from django.db import transaction
from django.core.exceptions import ValidationError as DjangoValidationError
from services.inventory_service import lock_and_validate_stock_delta
from rest_framework.exceptions import ValidationError
from .models import InventoryMovement
from .serializers import InventoryMovementSerializer
from .permissions import InventoryPermission
from services.inventory_analytics import (
    get_low_stock_products,
    get_top_products,
    get_inventory_value
)
from services.inventory_service import (
    get_inventory_value,
    get_low_stock_products,
    get_top_products
)


class InventoryMovementViewSet(viewsets.ModelViewSet):

    queryset = InventoryMovement.objects.all().order_by("-created_at", "-id")
    serializer_class = InventoryMovementSerializer
    permission_classes = [InventoryPermission]

    @transaction.atomic
    def perform_create(self, serializer):
        quantity = serializer.validated_data["quantity"]
        movement_type = serializer.validated_data["movement_type"]
        try:
            product, _ = lock_and_validate_stock_delta(
                serializer.validated_data["product"].pk,
                quantity if movement_type == "IN" else -quantity,
            )
        except DjangoValidationError as exc:
            raise ValidationError({"quantity": exc.messages})
        movement = serializer.save(user=self.request.user, product=product)

        logger.info(
            f"Inventory movement created by {self.request.user} "
            f"for product {movement.product.name} "
            f"quantity {movement.quantity}"
        )


@api_view(["GET"])
@permission_classes([InventoryPermission])
def inventory_value_report(request):

    logger.info(
        f"User {request.user} requested inventory value report"
    )

    data = get_inventory_value()

    return Response(data)

@api_view(["GET"])
@permission_classes([InventoryPermission])
def low_stock_report(request):

    logger.info(
        f"User {request.user} requested low stock report"
    )

    data = get_low_stock_products()

    return Response(data)

@api_view(["GET"])
@permission_classes([InventoryPermission])
def top_products_report(request):

    logger.info(
        f"User {request.user} requested top products report"
    )

    data = get_top_products()

    return Response(data)

logger = logging.getLogger("smartstock")

@api_view(["GET"])
def inventory_value_view(request):
    """
    Returns total value of inventory.
    """

    result = get_inventory_value()

    return Response(result)


@api_view(["GET"])
def low_stock_products_view(request):
    """
    Returns products with low stock.
    """

    threshold = int(request.GET.get("threshold", 5))

    result = get_low_stock_products(threshold)

    return Response(result)


@api_view(["GET"])
def top_products_view(request):
    """
    Returns products with highest stock.
    """

    limit = int(request.GET.get("limit", 5))

    result = get_top_products(limit)

    return Response(result)