from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("orders", "0002_orderline_item_name")]

    operations = [
        migrations.AddField(
            model_name="orderline",
            name="catalog_verified",
            field=models.BooleanField(default=False),
        ),
    ]
