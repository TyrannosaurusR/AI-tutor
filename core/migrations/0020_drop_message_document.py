from django.db import migrations


def delete_ask_messages(apps, schema_editor):
    Message = apps.get_model('core', 'Message')
    Message.objects.filter(agent='ask').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0019_section_extracted_images'),
    ]

    operations = [
        migrations.RunPython(delete_ask_messages, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='message',
            name='document',
        ),
    ]
