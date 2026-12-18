from django.apps.registry import Apps
from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor


def init_resource_type_tree_lock(apps: Apps, schema_editor: BaseDatabaseSchemaEditor):
    """
    初始化资源类型树的固定锁记录
    """
    model = apps.get_model("meta", "ResourceTypeTreeLock")
    model.objects.using(schema_editor.connection.alias).get_or_create(pk=1)


class Migration(migrations.Migration):
    dependencies = [
        ('meta', '0025_alter_enummappingcollectionrelation_related_type'),
    ]

    operations = [
        migrations.CreateModel(
            name='ResourceTypeTreeLock',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ],
            options={
                'verbose_name': '资源类型树互斥锁',
                'verbose_name_plural': '资源类型树互斥锁',
            },
        ),
        migrations.RunPython(init_resource_type_tree_lock, reverse_code=migrations.RunPython.noop),
    ]
