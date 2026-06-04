from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0018_rename_concept_card_to_deep_slide'),
    ]

    operations = [
        migrations.AddField(
            model_name='section',
            name='extracted_images',
            field=models.JSONField(blank=True, default=list),
        ),
    ]
