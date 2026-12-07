from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("products", "0003_stockmovement")]
    operations = [
        migrations.AlterField(model_name="product", name="category", field=models.ForeignKey(on_delete=models.PROTECT, to="products.category")),
        migrations.AlterField(model_name="stockmovement", name="product", field=models.ForeignKey(on_delete=models.PROTECT, related_name="movements", to="products.product")),
    ]
