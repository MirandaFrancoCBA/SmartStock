from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0001_initial")]
    operations = [
        migrations.AlterField(model_name="inventorymovement", name="product", field=models.ForeignKey(on_delete=models.PROTECT, to="products.product")),
    ]
