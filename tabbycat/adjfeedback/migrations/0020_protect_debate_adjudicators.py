import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('adjallocation', '0010_alter_adjudicatoradjudicatorconflict_unique_together_and_more'),
        ('adjfeedback', '0019_merge_20241106_0903'),
    ]

    operations = [
        migrations.AlterField(
            model_name='adjudicatorfeedback',
            name='source_adjudicator',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to='adjallocation.debateadjudicator', verbose_name='source adjudicator'),
        ),
    ]
