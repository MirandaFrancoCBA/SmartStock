from rest_framework import viewsets
from rest_framework.exceptions import ValidationError as APIValidationError
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models.deletion import ProtectedError
from services.inventory_service import adjust_product_stock
from django.db.models import Sum, F, Count
from inventory import models as inventory_models
from .models import Category, Supplier, Product, StockMovement
from .serializers import (
    CategorySerializer,
    SupplierSerializer,
    ProductSerializer,
    StockMovementSerializer
)
from .permissions import ProductPermission
from django.db import models as django_models
from rest_framework import filters
from rest_framework.decorators import action
from rest_framework.response import Response


class ProtectedDeleteMixin:
    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise APIValidationError({
                "detail": "No se puede eliminar este registro porque tiene datos asociados."
            })


class CategoryViewSet(ProtectedDeleteMixin, viewsets.ModelViewSet):
    queryset = Category.objects.all().order_by('name', 'id')
    serializer_class = CategorySerializer
    permission_classes = [ProductPermission]


class SupplierViewSet(viewsets.ModelViewSet):
    queryset = Supplier.objects.all().order_by('name', 'id')
    serializer_class = SupplierSerializer
    permission_classes = [ProductPermission]
    
class StockMovementViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = StockMovement.objects.all().order_by('-created_at')
    serializer_class = StockMovementSerializer


class ProductViewSet(ProtectedDeleteMixin, viewsets.ModelViewSet):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer
    permission_classes = [ProductPermission]
    filter_backends = [filters.SearchFilter]
    
    filterset_fields = ['category', 'supplier']

    search_fields = [
        'name',
        'sku'
    ]

    ordering_fields = [
        'price',
        'stock',
        'name'
    ]
    
    def get_queryset(self):
        queryset = Product.objects.all()
        low_stock = self.request.query_params.get('low_stock')
    
        if low_stock == 'true':
            queryset = queryset.filter(stock__lte=F('min_stock'))
    
        return queryset.order_by('name')
    
    @transaction.atomic
    def perform_update(self, serializer):
        instance = Product.objects.select_for_update().get(pk=serializer.instance.pk)
        serializer.instance = instance
        if serializer.validated_data.get('stock', instance.stock) < 0:
            raise APIValidationError({'stock': 'El stock no puede ser negativo.'})
        old_stock = instance.stock
        
        product = serializer.save()
        new_stock = product.stock

        if old_stock != new_stock:
            diff = new_stock - old_stock
            StockMovement.objects.create(
                product=product,
                user=self.request.user,
                quantity=abs(diff),
                movement_type='IN' if diff > 0 else 'OUT',
                notes="Cambio manual en edición de producto"
            )
    
    @action(detail=True, methods=['post'])
    def adjust_stock(self, request, pk=None):
        product = self.get_object()
        amount = request.data.get('amount')
        notes = request.data.get('notes', 'Ajuste manual')
        if notes is not None and not isinstance(notes, str):
            raise APIValidationError({'notes': 'Debe ser texto.'})
        try:
            product = adjust_product_stock(product.pk, amount, request.user, notes)
        except ValidationError as exc:
            raise APIValidationError({'amount': exc.messages})
        return Response({'status': 'stock updated', 'new_stock': product.stock})
    
    @action(detail=False, methods=['get'])
    def stats(self, request):
        inventory_value = Product.objects.aggregate(
            total=Sum(F('price') * F('stock'), output_field=django_models.FloatField())
        )['total'] or 0

        total_stock = Product.objects.aggregate(total=Sum('stock'))['total'] or 0

        active_alerts = Product.objects.filter(stock__lte=F('min_stock')).count()

        return Response({
            'inventory_value': inventory_value,
            'total_stock': total_stock,
            'active_alerts': active_alerts
        })