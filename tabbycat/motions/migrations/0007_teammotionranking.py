import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('draw', '0011_debate_scheduled_at'),
        ('motions', '0006_alter_debateteammotionpreference_unique_together_and_more'),
        ('participants', '0031_adjudicator_is_tester'),
    ]

    operations = [
        migrations.CreateModel(
            name='TeamMotionRanking',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('timestamp', models.DateTimeField(auto_now=True, verbose_name='timestamp')),
                ('coin_toss', models.BooleanField(default=False, help_text='Both teams vetoed the same motion and preferred different ones, so the debated motion was chosen at random', verbose_name='chosen by coin toss')),
                ('debate_team', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='team_motion_ranking', to='draw.debateteam', verbose_name='debate team')),
                ('debated_motion', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='motions.motion', verbose_name='debated motion')),
                ('preferred_motion', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='motions.motion', verbose_name='preferred motion')),
                ('submitter', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='participants.speaker', verbose_name='submitter')),
                ('vetoed_motion', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='+', to='motions.motion', verbose_name='vetoed motion')),
            ],
            options={
                'verbose_name': 'team motion ranking',
                'verbose_name_plural': 'team motion rankings',
            },
        ),
    ]
