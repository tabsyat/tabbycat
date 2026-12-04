from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from draw.types import DebateSide
from tournaments.models import Round
from utils.misc import reverse_tournament
from utils.tests import CompletedTournamentTestMixin

from ..models import TeamMotionRanking
from ..rankings import select_debated_motion, submit_team_ranking, RankingsLockedError


class FixedChoice:
    def __init__(self, index):
        self.index = index

    def choice(self, seq):
        return seq[self.index]


class SelectDebatedMotionTests(SimpleTestCase):

    motions = [1, 2, 3]

    def test_different_vetoes_leave_one_motion(self):
        self.assertEqual(select_debated_motion(self.motions, [(1, 3), (2, 1)]), (2, False))

    def test_same_veto_same_preference(self):
        self.assertEqual(select_debated_motion(self.motions, [(1, 3), (1, 3)]), (1, False))

    def test_same_veto_different_preferences_is_random(self):
        choices = [(1, 3), (2, 3)]
        self.assertEqual(select_debated_motion(self.motions, choices, rng=FixedChoice(0)), (1, True))
        self.assertEqual(select_debated_motion(self.motions, choices, rng=FixedChoice(1)), (2, True))

    def test_more_than_three_motions(self):
        self.assertEqual(select_debated_motion([1, 2, 3, 4], [(2, 1), (2, 4)]), (2, False))
        self.assertEqual(select_debated_motion([1, 2, 3, 4], [(2, 1), (3, 4)], rng=FixedChoice(1)), (3, True))


class TeamMotionRankingTestMixin(CompletedTournamentTestMixin):

    round_seq = 4

    def setUp(self):
        super().setUp()
        self.tournament.preferences['motions__enable_motions'] = True
        self.tournament.preferences['motions__motion_vetoes_enabled'] = True
        self.tournament.preferences['motions__team_motion_rankings'] = True
        self.tournament.preferences['debate_rules__teams_in_debate'] = 2
        self.round.draw_status = Round.Status.RELEASED
        self.round.motions_status = Round.MotionsStatus.MOTIONS_RELEASED
        self.round.save()

        self.debate = self.round.debate_set.order_by('id').first()
        self.aff_dt = self.debate.get_dt(DebateSide.AFF)
        self.neg_dt = self.debate.get_dt(DebateSide.NEG)
        self.aff_speaker = self.aff_dt.team.speaker_set.first()
        self.neg_speaker = self.neg_dt.team.speaker_set.first()
        for i, speaker in enumerate([self.aff_speaker, self.neg_speaker]):
            speaker.url_key = 'rankingtestkey%d' % i
            speaker.save()

        self.m1, self.m2, self.m3 = [rm.motion for rm in self.round.roundmotion_set.order_by('seq')]
        cache.clear()

    def ranking_url(self, speaker):
        return reverse_tournament('motions-team-ranking', self.tournament, kwargs={'url_key': speaker.url_key})

    def submit(self, speaker, preferred, vetoed):
        return self.client.post(self.ranking_url(speaker),
            {'preferred_motion': preferred.id, 'vetoed_motion': vetoed.id})


class TeamMotionRankingViewTests(TeamMotionRankingTestMixin, TestCase):

    def test_disabled_without_preference(self):
        self.tournament.preferences['motions__team_motion_rankings'] = False
        cache.clear()
        response = self.client.get(self.ranking_url(self.aff_speaker))
        self.assertEqual(response.status_code, 403)

    def test_full_flow(self):
        response = self.client.get(self.ranking_url(self.aff_speaker))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([t['submitted'] for t in response.context['team_statuses']], [False, False])
        self.assertFalse(response.context['locked'])

        self.submit(self.aff_speaker, self.m1, self.m3)
        response = self.client.get(self.ranking_url(self.neg_speaker))
        self.assertEqual([t['submitted'] for t in response.context['team_statuses']], [True, False])
        self.assertEqual([t['ranking'] for t in response.context['team_statuses']], [None, None])
        self.assertFalse(response.context['locked'])

        self.submit(self.neg_speaker, self.m2, self.m1)
        rankings = TeamMotionRanking.objects.filter(debate_team__debate=self.debate)
        self.assertEqual(rankings.count(), 2)
        self.assertTrue(all(v.debated_motion == self.m2 and not v.chosen_randomly for v in rankings))

        response = self.client.get(self.ranking_url(self.aff_speaker))
        self.assertEqual([t['submitted'] for t in response.context['team_statuses']], [True, True])
        self.assertTrue(response.context['locked'])
        self.assertEqual(response.context['debated_round_motion'].motion, self.m2)
        self.assertFalse(response.context['chosen_randomly'])
        rankings = [[item['seq'] for item in t['ranking']] for t in response.context['team_statuses']]
        self.assertEqual(rankings, [[1, 2, 3], [2, 3, 1]])

    def test_team_labels(self):
        response = self.client.get(self.ranking_url(self.aff_speaker))
        labels = [t['label'] for t in response.context['team_statuses']]
        self.assertNotIn('Team 1', labels)

        self.debate.sides_confirmed = False
        self.debate.save()
        response = self.client.get(self.ranking_url(self.aff_speaker))
        self.assertEqual([t['label'] for t in response.context['team_statuses']], ['Team 1', 'Team 2'])

    def test_debated_motion_shows_current_text(self):
        self.submit(self.aff_speaker, self.m1, self.m3)
        self.submit(self.neg_speaker, self.m2, self.m1)
        self.m2.text = 'This House would test edited motions'
        self.m2.save()
        response = self.client.get(self.ranking_url(self.aff_speaker))
        self.assertContains(response, 'This House would test edited motions', count=2)

    def test_team_can_change_before_other_team_submits(self):
        self.submit(self.aff_speaker, self.m1, self.m3)
        self.submit(self.aff_speaker, self.m2, self.m1)
        ranking = TeamMotionRanking.objects.get(debate_team=self.aff_dt)
        self.assertEqual((ranking.preferred_motion, ranking.vetoed_motion), (self.m2, self.m1))
        self.assertFalse(ranking.locked)

    def test_cannot_change_after_lock(self):
        self.submit(self.aff_speaker, self.m1, self.m3)
        self.submit(self.neg_speaker, self.m2, self.m1)
        self.submit(self.aff_speaker, self.m3, self.m2)
        ranking = TeamMotionRanking.objects.get(debate_team=self.aff_dt)
        self.assertEqual((ranking.preferred_motion, ranking.vetoed_motion), (self.m1, self.m3))
        self.assertEqual(ranking.debated_motion, self.m2)

    def test_cannot_prefer_and_veto_same_motion(self):
        response = self.submit(self.aff_speaker, self.m1, self.m1)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].errors)
        self.assertFalse(TeamMotionRanking.objects.exists())

    def test_current_ranking(self):
        response = self.client.get(self.ranking_url(self.aff_speaker))
        self.assertIsNone(response.context['team_statuses'][0]['ranking'])
        self.submit(self.aff_speaker, self.m3, self.m2)
        response = self.client.get(self.ranking_url(self.aff_speaker))
        ranking = [(item['seq'], str(item['label'])) for item in response.context['team_statuses'][0]['ranking']]
        self.assertEqual(ranking, [(3, 'Preferred'), (1, ''), (2, 'Vetoed')])

    def test_motions_not_released(self):
        self.round.motions_status = Round.MotionsStatus.NOT_RELEASED
        self.round.save()
        response = self.client.get(self.ranking_url(self.aff_speaker))
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.context['unavailable_reason'])
        self.submit(self.aff_speaker, self.m1, self.m3)
        self.assertFalse(TeamMotionRanking.objects.exists())

    def test_landing_page_link(self):
        url = reverse_tournament('privateurls-person-index', self.tournament,
            kwargs={'url_key': self.aff_speaker.url_key})
        response = self.client.get(url)
        self.assertEqual(response.context['team_ranking_url'], self.ranking_url(self.aff_speaker))
        self.assertFalse(response.context['team_ranking_locked'])
        self.assertNotContains(response, 'teams submitted')
        self.assertNotContains(response, 'You will be debating')

        submit_team_ranking(self.aff_dt, self.m1, self.m3)
        submit_team_ranking(self.neg_dt, self.m2, self.m1)
        response = self.client.get(url)
        self.assertTrue(response.context['team_ranking_locked'])
        self.assertContains(response, 'You will be debating')
        self.assertContains(response, self.m2.text)


class SubmitTeamRankingTests(TeamMotionRankingTestMixin, TestCase):

    def test_random_when_same_veto_different_preferences(self):
        submit_team_ranking(self.aff_dt, self.m1, self.m3, rng=FixedChoice(1))
        ranking = submit_team_ranking(self.neg_dt, self.m2, self.m3, rng=FixedChoice(1))
        self.assertTrue(ranking.chosen_randomly)
        self.assertEqual(ranking.debated_motion, self.m2)

    def test_notifies_debate_on_submit(self):
        with patch('motions.rankings.notify_ranking_change') as notify:
            with self.captureOnCommitCallbacks(execute=True):
                submit_team_ranking(self.aff_dt, self.m1, self.m3)
            notify.assert_called_once_with(self.debate, self.aff_dt.id, False)
            notify.reset_mock()
            with self.captureOnCommitCallbacks(execute=True):
                submit_team_ranking(self.neg_dt, self.m2, self.m1)
            notify.assert_called_once_with(self.debate, self.neg_dt.id, True)

    def test_locked_raises(self):
        submit_team_ranking(self.aff_dt, self.m1, self.m3)
        submit_team_ranking(self.neg_dt, self.m2, self.m1)
        with self.assertRaises(RankingsLockedError):
            submit_team_ranking(self.aff_dt, self.m2, self.m3)


class BallotPrefillFromTeamRankingsTests(TeamMotionRankingTestMixin, TestCase):

    def setUp(self):
        super().setUp()
        user = get_user_model().objects.create(username='ranking_admin', is_superuser=True)
        self.client.force_login(user)

    def get_new_ballot_form(self):
        url = reverse_tournament('results-ballotset-new', self.tournament, kwargs={'debate_id': self.debate.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.context['form']

    def test_new_ballot_filled_once_locked(self):
        submit_team_ranking(self.aff_dt, self.m1, self.m3)
        submit_team_ranking(self.neg_dt, self.m2, self.m1)
        form = self.get_new_ballot_form()
        self.assertEqual(form.initial['motion'].motion, self.m2)
        self.assertEqual(form.initial[form._fieldname_motion_veto(DebateSide.AFF)].motion, self.m3)
        self.assertEqual(form.initial[form._fieldname_motion_veto(DebateSide.NEG)].motion, self.m1)

    def test_new_ballot_not_filled_before_lock(self):
        submit_team_ranking(self.aff_dt, self.m1, self.m3)
        form = self.get_new_ballot_form()
        self.assertNotIn(form._fieldname_motion_veto(DebateSide.AFF), form.initial)
