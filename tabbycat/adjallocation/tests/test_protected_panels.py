from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.db.models import ProtectedError
from django.test import TestCase

from adjallocation.consumers import AdjudicatorAllocationWorkerConsumer
from adjallocation.models import DebateAdjudicator, PreformedPanel, PreformedPanelAdjudicator
from adjfeedback.models import AdjudicatorFeedback
from availability.utils import activate_all
from draw.consumers import DebateEditConsumer
from participants.models import Adjudicator
from results.models import BallotSubmission, SpeakerScoreByAdj, TeamScoreByAdj
from tournaments.models import Round
from utils.misc import reverse_tournament
from utils.tests import CompletedTournamentTestMixin


class ProtectedPanelsTestCase(CompletedTournamentTestMixin, TestCase):
    """Adjudicators with scoresheets or feedback can't be taken off a debate."""

    round_seq = 1

    def setUp(self):
        super().setUp()
        AdjudicatorFeedback.objects.all().delete()  # each test adds what it needs
        self.debate, self.other_debate = self.round.debate_set.order_by('id')[:2]
        self.user = get_user_model().objects.create_superuser('protected', password='protected')
        self.client.force_login(self.user)

    def delete_ballots(self):
        BallotSubmission.objects.filter(debate__round=self.round).delete()

    def add_feedback(self, debate):
        source, target = debate.debateadjudicator_set.order_by('id')[:2]
        return AdjudicatorFeedback.objects.create(source_adjudicator=source, adjudicator=target.adjudicator, score=3)

    def panel(self, debate):
        return {(da.pk, da.adjudicator_id, da.type) for da in DebateAdjudicator.objects.filter(debate=debate)}

    def roles(self, debate):
        roles = {'C': [], 'P': [], 'T': []}
        for da in debate.debateadjudicator_set.order_by('id'):
            roles[da.type].append(da.adjudicator_id)
        return roles


class ManualEditTests(ProtectedPanelsTestCase):

    def setUp(self):
        super().setUp()
        self.consumer = DebateEditConsumer()
        self.consumer._tournament_from_url = self.tournament
        self.consumer.round = self.round
        self.consumer.send_json = Mock()
        self.consumer.return_attributes = Mock()

    def swap_chairs(self):
        first, second = self.roles(self.debate), self.roles(self.other_debate)
        first['C'], second['C'] = second['C'], first['C']
        self.consumer.receive_json({
            'adjudicators': [
                {'id': self.debate.pk, 'adjudicators': first},
                {'id': self.other_debate.pk, 'adjudicators': second},
            ],
            'componentID': 1234,
        })

    def assert_swap_refused(self):
        panels = self.panel(self.debate), self.panel(self.other_debate)
        roles = {debate.pk: self.roles(debate) for debate in (self.debate, self.other_debate)}

        self.swap_chairs()

        self.assertEqual((self.panel(self.debate), self.panel(self.other_debate)), panels)
        self.consumer.return_attributes.assert_not_called()
        payload = self.consumer.send_json.call_args.args[0]
        # Without the component ID, the sender's page also takes the saved panels.
        self.assertNotIn('componentID', payload)
        self.assertEqual({
            d['id']: {role: sorted(adjs) for role, adjs in d['adjudicators'].items()} for d in payload['debatesOrPanels']
        }, {pk: {role: sorted(adjs) for role, adjs in r.items()} for pk, r in roles.items()})
        self.assertEqual(payload['message']['type'], 'danger')
        return payload['message']['text']

    def test_swap_refused_with_scoresheets(self):
        scores = SpeakerScoreByAdj.objects.count(), TeamScoreByAdj.objects.count()
        self.assertTrue(SpeakerScoreByAdj.objects.filter(debate_adjudicator__debate=self.debate).exists())

        message = self.assert_swap_refused()

        self.assertIn(self.debate.adjudicators.chair.name, message)
        self.assertEqual((SpeakerScoreByAdj.objects.count(), TeamScoreByAdj.objects.count()), scores)

    def test_swap_refused_with_feedback_from_one_debate(self):
        """The other debate could be saved, but then the adjudicator would be on both panels."""
        self.delete_ballots()
        feedback = self.add_feedback(self.debate)
        DebateAdjudicator.objects.filter(debate=self.debate, type='C').update(type='P')
        DebateAdjudicator.objects.filter(pk=feedback.source_adjudicator_id).update(type='C')

        message = self.assert_swap_refused()

        self.assertIn(feedback.source_adjudicator.adjudicator.name, message)
        self.assertTrue(AdjudicatorFeedback.objects.filter(pk=feedback.pk).exists())

    def test_names_escaped_in_message(self):
        Adjudicator.objects.filter(debateadjudicator__debate=self.debate).update(name="<b>Adjudicator</b>")

        self.assertIn("&lt;b&gt;Adjudicator&lt;/b&gt;", self.assert_swap_refused())

    def test_swap_allowed_without_scoresheets_or_feedback(self):
        self.delete_ballots()
        chairs = self.roles(self.debate)['C'], self.roles(self.other_debate)['C']

        self.swap_chairs()

        self.consumer.send_json.assert_not_called()
        self.consumer.return_attributes.assert_called_once()
        self.assertEqual((self.roles(self.other_debate)['C'], self.roles(self.debate)['C']), chairs)

    def test_move_after_refused_move(self):
        """The page still shows the first move when the second is made, so the second
        doesn't mention the debate that the adjudicator is actually still in."""
        third_debate = self.round.debate_set.order_by('id')[2]
        first, second, third = self.roles(self.debate), self.roles(self.other_debate), self.roles(third_debate)
        adj = first['C'][0]
        self.consumer.receive_json({'adjudicators': [
            {'id': self.debate.pk, 'adjudicators': {**first, 'C': []}},
            {'id': self.other_debate.pk, 'adjudicators': {**second, 'P': second['P'] + [adj]}},
        ]})
        self.consumer.receive_json({'adjudicators': [
            {'id': self.other_debate.pk, 'adjudicators': second},
            {'id': third_debate.pk, 'adjudicators': {**third, 'P': third['P'] + [adj]}},
        ]})

        seats = DebateAdjudicator.objects.filter(debate__round=self.round, adjudicator=adj)
        self.assertEqual([seat.debate for seat in seats], [self.debate])
        self.assertEqual(self.consumer.send_json.call_count, 2)
        self.consumer.return_attributes.assert_not_called()
        payload = self.consumer.send_json.call_args.args[0]
        self.assertIn("out of date", payload['message']['text'])
        # The page also gets the debate that it had wrong
        self.assertEqual({d['id'] for d in payload['debatesOrPanels']}, {self.debate.pk, self.other_debate.pk, third_debate.pk})

    def test_role_change_allowed_with_scoresheets(self):
        scores = SpeakerScoreByAdj.objects.count()
        roles = self.roles(self.debate)
        roles['C'][0], roles['P'][0] = roles['P'][0], roles['C'][0]

        self.consumer.receive_json({'adjudicators': [{'id': self.debate.pk, 'adjudicators': roles}]})

        self.consumer.send_json.assert_not_called()
        self.assertEqual(self.roles(self.debate)['C'], roles['C'])
        self.assertEqual(SpeakerScoreByAdj.objects.count(), scores)


class AutoAllocationTests(ProtectedPanelsTestCase):

    def allocate(self, preformed):
        activate_all(self.round)
        Round.objects.filter(pk=self.round.pk).update(draw_status=Round.Status.CONFIRMED)
        consumer = AdjudicatorAllocationWorkerConsumer()
        with patch.object(consumer, 'return_error') as return_error:
            consumer.allocate_debate_adjs({'extra': {
                'round_id': self.round.pk, 'user_id': self.user.pk, 'group_name': 'debates_test',
                'settings': {'usePreformedPanels': preformed, 'allocationMethod': 'direct'},
            }})
        return return_error

    def test_refused(self):
        panel = PreformedPanel.objects.create(round=self.round, room_rank=1)
        panel.preformedpaneladjudicator_set.create(adjudicator=self.tournament.adjudicator_set.first(), type='C')
        panels = {debate.pk: self.panel(debate) for debate in self.round.debate_set.all()}
        for preformed in (True, False):
            with self.subTest(preformed=preformed):
                return_error = self.allocate(preformed)
                return_error.assert_called_once()
                self.assertIn("scores or feedback", return_error.call_args.args[1])
                self.assertEqual({debate.pk: self.panel(debate) for debate in self.round.debate_set.all()}, panels)


class DeletionTests(ProtectedPanelsTestCase):

    def regenerate(self):
        return self.client.post(self.reverse_url('draw-regenerate'),
            {'round_name': self.round.name, 'overwrite_preformed_panels': True})

    def test_draw_regeneration_refused(self):
        panel = PreformedPanel.objects.create(round=self.round, room_rank=99)
        ndebates = self.round.debate_set.count()

        response = self.regenerate()

        self.assertContains(response, "scores or feedback")
        self.assertEqual(self.round.debate_set.count(), ndebates)
        self.assertEqual(self.round.preformedpanel_set.get(), panel)

    def test_draw_regeneration_allowed_without_scoresheets_or_feedback(self):
        self.delete_ballots()
        ndebates = self.round.debate_set.count()
        nadjudicators = DebateAdjudicator.objects.filter(debate__round=self.round).count()

        response = self.regenerate()

        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.round.debate_set.exists())
        self.assertEqual(self.round.preformedpanel_set.count(), ndebates)
        self.assertEqual(PreformedPanelAdjudicator.objects.filter(panel__round=self.round).count(), nadjudicators)

    def test_deletedraw_command_refused(self):
        with self.assertRaisesMessage(CommandError, "scores or feedback"):
            call_command('deletedraw', 'R1', '--confirm', 'R1', '-t', self.tournament.slug)
        self.assertTrue(self.round.debate_set.exists())

    def test_api_deletion_refused(self):
        adjudicator = self.debate.adjudicators.chair
        for name, kwargs, obj in (
            ('api-pairing-list', {'round_seq': self.round.seq}, self.debate),
            ('api-pairing-detail', {'round_seq': self.round.seq, 'debate_pk': self.debate.pk}, self.debate),
            ('api-adjudicator-detail', {'pk': adjudicator.pk}, adjudicator),
        ):
            with self.subTest(view=name):
                response = self.client.delete(reverse_tournament(name, self.tournament, kwargs=kwargs))
                self.assertEqual(response.status_code, 409)
                self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())

    def test_api_panel_change_refused(self):
        panel = self.panel(self.debate)
        adjudicator = self.tournament.adjudicator_set.exclude(debateadjudicator__debate=self.debate).first()
        url = reverse_tournament('api-adjudicator-detail', self.tournament, kwargs={'pk': adjudicator.pk})

        response = self.client.patch(
            reverse_tournament('api-pairing-detail', self.tournament, kwargs={'round_seq': self.round.seq, 'debate_pk': self.debate.pk}),
            {'adjudicators': {'chair': f'http://testserver{url}', 'panellists': [], 'trainees': []}},
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(self.panel(self.debate), panel)

    def test_ballot_then_debate_can_be_deleted(self):
        with self.assertRaises(ProtectedError):
            self.debate.delete()
        self.debate.ballotsubmission_set.all().delete()
        self.debate.delete()
