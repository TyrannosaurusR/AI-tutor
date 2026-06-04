from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0017_message_document_alter_message_concept'),
    ]

    operations = [
        migrations.RenameField(
            model_name='concept',
            old_name='card',
            new_name='deep_slide',
        ),
    ]
