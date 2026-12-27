import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('adjallocation', '0010_alter_adjudicatoradjudicatorconflict_unique_together_and_more'),
        ('results', '0022_single_confirmed_ballot'),
    ]

    operations = [
        migrations.AlterField(
            model_name='speakerscorebyadj',
            name='debate_adjudicator',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='adjallocation.debateadjudicator', verbose_name='debate adjudicator'),
        ),
        migrations.AlterField(
            model_name='teamscorebyadj',
            name='debate_adjudicator',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='adjallocation.debateadjudicator', verbose_name='debate adjudicator'),
        ),
    ]
