# SPDX-License-Identifier: AGPL-3.0-only
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="IdentityAssociation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name="ID")),
                ("issuer", models.CharField(db_collation="C", max_length=512)),
                ("subject", models.CharField(db_collation="C", max_length=255)),
                ("enabled", models.BooleanField(default=False)),
                ("user", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="work_identity_association",
                                             to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.AddConstraint(
            model_name="identityassociation",
            constraint=models.UniqueConstraint(fields=("issuer", "subject"),
                                               name="work_identity_principal_unique"),
        ),
        migrations.AddConstraint(
            model_name="identityassociation",
            constraint=models.CheckConstraint(
                condition=~models.Q(issuer="") & ~models.Q(subject=""),
                name="work_identity_principal_nonempty"),
        ),
    ]
