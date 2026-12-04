from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('motions', '0007_teammotionranking'),
    ]

    operations = [
        migrations.RenameField(
            model_name='teammotionranking',
            old_name='coin_toss',
            new_name='chosen_randomly',
        ),
        migrations.AlterField(
            model_name='teammotionranking',
            name='chosen_randomly',
            field=models.BooleanField(default=False, help_text='Both teams vetoed the same motion and preferred different ones, so the debated motion was chosen at random', verbose_name='chosen randomly'),
        ),
    ]
