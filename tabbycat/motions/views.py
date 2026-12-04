import json

from django.conf import settings
from django.contrib import messages
from django.db.models import OuterRef, Prefetch, Q, Subquery
from django.http import HttpResponseRedirect
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext, override
from django.views.generic.base import TemplateView
from django.views.generic.edit import FormView
from django_summernote.widgets import SummernoteWidget

from actionlog.mixins import LogActionMixin
from actionlog.models import ActionLogEntry
from draw.models import DebateTeam
from notifications.models import BulkNotification, ParticipantWebPushDevice
from notifications.views import RoleColumnMixin, RoundTemplateEmailCreateView
from participants.models import Speaker
from results.models import BallotSubmission
from tournaments.mixins import (CurrentRoundMixin, OptionalAssistantTournamentPageMixin,
                                PersonalizablePublicTournamentPageMixin, PublicTournamentPageMixin, RoundMixin,
                                SingleObjectByRandomisedUrlMixin, TournamentMixin)
from tournaments.models import Round
from tournaments.utils import get_side_name
from users.permissions import Permission
from utils.misc import redirect_round, reverse_tournament
from utils.mixins import AdministratorMixin
from utils.views import ModelFormSetView, PostOnlyRedirectView

from .forms import TeamMotionRankingForm
from .models import Motion, RoundMotion, TeamMotionRanking
from .rankings import get_ranking_unavailable_reason, RankingsLockedError, submit_team_ranking, team_rankings_enabled
from .statistics import MotionBPStatsCalculator, MotionTwoTeamStatsCalculator, RoundMotionBPStatsCalculator, RoundMotionTwoTeamStatsCalculator


class PublicMotionsView(PublicTournamentPageMixin, TemplateView):
    public_page_preference = 'public_motions'
    template_name = 'public_motions.html'

    def get_context_data(self, **kwargs):
        order_by = 'seq' if self.tournament.pref('public_motions_order') == 'forward' else '-seq'

        # Include rounds whether *either* motions are released *or* it's this
        # round or a previous round. The template checks motion_released again
        # and displays a "not released" message if motions are not released.
        filter_q = Q(motions_status=Round.MotionsStatus.MOTIONS_RELEASED) | Q(seq__lte=self.tournament.current_round_seq_limit)

        kwargs['rounds'] = self.tournament.round_set.filter(filter_q).order_by(
                order_by).prefetch_related(Prefetch('roundmotion_set',
                    queryset=RoundMotion.objects.order_by('seq').select_related('motion')))
        return super().get_context_data(**kwargs)


class EditMotionsView(AdministratorMixin, LogActionMixin, RoundMixin, ModelFormSetView):
    # Django doesn't have a class-based view for formsets, so this implements
    # the form processing analogously to FormView, with less decomposition.
    view_permission = Permission.VIEW_MOTION
    edit_permission = Permission.EDIT_MOTION
    template_name = 'motions_edit.html'
    action_log_type = ActionLogEntry.ActionType.MOTION_EDIT
    formset_model = Motion

    def get_formset_factory_kwargs(self):
        excludes = ['tournament', 'rounds', 'round', 'id']

        nexisting = self.get_formset_queryset().count()
        if self.tournament.pref('enable_motions'):
            delete = True
            extra = max(3 - nexisting, 0)
        else:
            excludes.append('seq')
            extra = max(1 - nexisting, 0)
            delete = nexisting > 1  # if there's more than one, allow deletion

        return {'can_delete': delete, 'exclude': excludes, 'extra': extra, 'widgets': {'info_slide': SummernoteWidget(attrs={'height': 150, 'class': 'form-summernote'})}}

    def get_formset_kwargs(self):
        nexisting = self.get_formset_queryset().count()
        nmotions = 3 if self.tournament.pref('enable_motions') else 1
        initial = [{'seq': i} for i in range(nexisting+1, nmotions+1)]
        return {'initial': initial}

    def get_formset_queryset(self):
        roundmotions = self.round.roundmotion_set.filter(motion=OuterRef('pk'))
        return self.round.motion_set.all().order_by(Subquery(roundmotions.values('seq')[:1]))

    def formset_valid(self, formset):
        motions = formset.save(commit=False)
        for motion in motions:
            motion.created = motion.pk is None
            motion.tournament = self.tournament
            motion.save()

        for motion in formset.deleted_objects:
            motion.delete()

        if len(motions) == 1 and motions[0].created:
            BallotSubmission.objects.filter(debate__round=self.round, motion__isnull=True).update(motion=motions[0])

        for i, motion in enumerate(motions, start=1):
            if not motion.created:  # Do not re-create associated RoundMotion if merely modifying
                continue

            RoundMotion(motion=motion, round=self.round, seq=i).save()
            self.log_action(content_object=motion)

        return self.show_message(len(motions), len(formset.deleted_objects))

    def show_message(self, count, deleted):
        if not self.tournament.pref('enable_motions') and count == 1:
            messages.success(self.request, _("The motion has been saved."))
        elif count > 0:
            messages.success(self.request, ngettext("%(count)d motion has been saved.",
                "%(count)d motions have been saved.", count) % {'count': count})

        if deleted > 0:
            messages.success(self.request, ngettext("%(count)d motion has been deleted.",
                "%(count)d motions have been deleted.", deleted) % {'count': deleted})

        return redirect_round('draw-display', self.round)


class CopyMotionsView(EditMotionsView):
    formset_model = RoundMotion

    def get_formset_queryset(self):
        return self.round.roundmotion_set.all()

    def formset_valid(self, formset):
        motions = formset.save(commit=False)
        for i, motion in enumerate(motions, start=1):
            if not self.tournament.pref('enable_motions'):
                motion.seq = i
            motion.round = self.round
            motion.save()

            self.log_action(content_object=motion.motion)

        for rm in formset.deleted_objects:
            rm.delete()

        return self.show_message(len(motions), len(formset.deleted_objects))


class CopyPreviousMotionsView(AdministratorMixin, LogActionMixin, RoundMixin, PostOnlyRedirectView):
    round_redirect_pattern_name = 'draw-display'
    action_log_type = ActionLogEntry.ActionType.MOTION_EDIT

    def post(self, request, *args, **kwargs):
        self.round.roundmotion_set.all().delete()
        if self.round.prev is None:
            messages.error(self.request, _("Motions cannot be copied to the first round."))
            return super().post(request, *args, **kwargs)

        motions = self.round.prev.roundmotion_set.select_related('motion')
        new_motions = []

        for motion in motions:
            new_motions.append(RoundMotion(motion=motion.motion, seq=motion.seq, round=self.round))
            self.log_action(content_object=motion.motion)

        RoundMotion.objects.bulk_create(new_motions)
        messages.success(request, ngettext(
            "Reused the motion from the previous round.",
            "Reused the %(count)d motions from the previous round.",
            len(new_motions)) % {'count': len(new_motions)})
        return super().post(request, *args, **kwargs)


class BaseReleaseMotionsView(AdministratorMixin, LogActionMixin, RoundMixin, PostOnlyRedirectView):

    round_redirect_pattern_name = 'draw-display'

    def post(self, request, *args, **kwargs):
        round = self.round
        round.motions_status = self.motions_status
        round.save()
        self.log_action()

        if self.motions_status == Round.MotionsStatus.MOTIONS_RELEASED and settings.ENABLE_PUSH_NOTIFICATIONS:
            n_motions = self.round.motion_set.count()
            notification_title = _("%(tournament)s - %(round)s") % {'tournament': self.tournament.short_name, 'round': self.round.name}
            for device in ParticipantWebPushDevice.objects.filter(tournament=self.tournament):
                with override(device.language or 'en'):
                    device.send_message(
                        message=json.dumps({
                            "title": notification_title,
                            "message": ngettext("The motion has been released.", "The motions have been released.", n_motions),
                            "url": self.request.build_absolute_uri(reverse_tournament('motions-public', self.tournament)),
                        }),
                    )

        messages.success(request, self.message_text)
        return super().post(request, *args, **kwargs)


class ReleaseMotionsView(BaseReleaseMotionsView):
    edit_permission = Permission.RELEASE_MOTION

    action_log_type = ActionLogEntry.ActionType.MOTIONS_RELEASE
    motions_status = Round.MotionsStatus.MOTIONS_RELEASED

    @property
    def message_text(self):
        return ngettext("Released the motion.", "Released the motions.", self.round.motion_set.count())

    def post(self, request, *args, **kwargs):
        preparation_time = self.tournament.pref('preparation_time')

        if preparation_time > -1:
            self.round.starts_at = timezone.now() + timezone.timedelta(minutes=preparation_time)
            self.round.save()

        return super().post(request, *args, **kwargs)


class UnreleaseMotionsView(BaseReleaseMotionsView):

    action_log_type = ActionLogEntry.ActionType.MOTIONS_UNRELEASE
    motions_status = Round.MotionsStatus.NOT_RELEASED

    @property
    def message_text(self):
        return ngettext("Unreleased the motion.", "Unreleased the motions.", self.round.motion_set.count())


class ReleaseInfoSlidesView(BaseReleaseMotionsView):
    edit_permission = Permission.RELEASE_MOTION

    action_log_type = ActionLogEntry.ActionType.MOTIONS_RELEASE
    motions_status = Round.MotionsStatus.INFO_SLIDES_RELEASED

    @property
    def message_text(self):
        return ngettext("Released the info-slide.", "Released the info-slides.", self.round.motion_set.count())


class BaseDisplayMotionsView(RoundMixin, TemplateView):

    template_name = 'show.html'

    def get_context_data(self, **kwargs):
        kwargs['motions'] = self.round.roundmotion_set.select_related('motion').order_by('seq')
        kwargs['motions_length'] = sum(len(i.motion.text) for i in kwargs['motions'])
        kwargs['infos'] = self.round.roundmotion_set.select_related('motion').exclude(motion__info_slide="").order_by('seq')
        kwargs['infos_length'] = sum(len(i.motion.info_slide) for i in kwargs['infos'])
        return super().get_context_data(**kwargs)


class AdminDisplayMotionsView(AdministratorMixin, BaseDisplayMotionsView):
    view_permission = Permission.DISPLAY_MOTION


class AssistantDisplayMotionsView(CurrentRoundMixin, OptionalAssistantTournamentPageMixin, BaseDisplayMotionsView):
    assistant_page_permissions = ['all_areas']


class EmailMotionReleaseView(RoleColumnMixin, RoundTemplateEmailCreateView):
    page_subtitle = _("Round Motions")

    event = BulkNotification.EventType.MOTIONS
    subject_template = 'motion_email_subject'
    message_template = 'motion_email_message'

    round_redirect_pattern_name = 'draw-display'
    template_variables = RoundTemplateEmailCreateView.template_variables + [
        ("ROUND", gettext_lazy("round name")),
        ("MOTIONS", gettext_lazy("list of released motions")),
    ]

    def get_default_send_queryset(self):
        return Speaker.objects.filter(team__round_availabilities__round=self.round, email__isnull=False).exclude(email__exact="")


class BaseMotionStatisticsView(TournamentMixin, TemplateView):
    template_name = 'motion_statistics.html'
    page_title = gettext_lazy("Motion Statistics")
    page_emoji = '💭'

    for_public = False

    def get_context_data(self, **kwargs):
        kwargs['statistics'] = self.get_statistics()
        kwargs['type'] = self.stats_type
        kwargs['for_public'] = self.for_public
        kwargs['stage'] = {'PRELIM': Round.Stage.PRELIMINARY, 'ELIM': Round.Stage.ELIMINATION}
        return super().get_context_data(**kwargs)

    def get_statistics(self, *args, **kwargs):
        if self.tournament.pref('teams_in_debate') == 2:
            return self.two_team_statistics_generator(self.tournament, *args, **kwargs)
        elif self.tournament.pref('teams_in_debate') == 4 and not self.tournament.pref('margin_includes_dissenters'):
            return self.bp_statistics_generator(self.tournament, *args, **kwargs)


class RoundMotionStatisticsView(BaseMotionStatisticsView):
    stats_type = "round"
    two_team_statistics_generator = RoundMotionTwoTeamStatsCalculator
    bp_statistics_generator = RoundMotionBPStatsCalculator


class GlobalMotionStatisticsView(BaseMotionStatisticsView):
    stats_type = "global"
    two_team_statistics_generator = MotionTwoTeamStatsCalculator
    bp_statistics_generator = MotionBPStatsCalculator


class BasePublicMotionStatisticsView(PublicTournamentPageMixin):
    """Base class for public motion tabs

    Motion context provided in subclasses."""
    public_page_preference = 'motion_tab_released'
    cache_timeout = settings.TAB_PAGES_CACHE_TIMEOUT
    for_public = True


class AdminRoundMotionStatisticsView(AdministratorMixin, RoundMotionStatisticsView):
    view_permission = Permission.VIEW_MOTIONSTAB


class AdminGlobalMotionStatisticsView(AdministratorMixin, GlobalMotionStatisticsView):
    view_permission = Permission.VIEW_MOTIONSTAB


class PublicRoundMotionStatisticsView(BasePublicMotionStatisticsView, RoundMotionStatisticsView):
    pass


class PublicGlobalMotionStatisticsView(BasePublicMotionStatisticsView, GlobalMotionStatisticsView):
    pass


class TeamMotionRankingView(SingleObjectByRandomisedUrlMixin, PersonalizablePublicTournamentPageMixin, FormView):
    template_name = 'team_motion_ranking.html'
    page_title = gettext_lazy("Motion Rankings")
    page_emoji = '🔢'
    model = Speaker
    tournament_field_name = 'team__tournament'

    def is_page_enabled(self, tournament):
        return team_rankings_enabled(tournament)

    def populate_objects(self):
        self.object = self.get_object()
        rounds = self.tournament.current_rounds or [self.tournament.current_round]
        self.debate_team = DebateTeam.objects.filter(
            team=self.object.team, debate__round__in=rounds,
        ).select_related('debate__round').order_by('debate__round__seq').first()

        self.rankings = []
        if self.debate_team is None:
            self.unavailable_reason = _("It looks like your team doesn't have a debate this round.")
            return
        self.debate = self.debate_team.debate
        self.round = self.debate.round
        self.debate_teams = list(self.debate.debateteam_set.select_related('team').order_by('side'))
        self.unavailable_reason = get_ranking_unavailable_reason(self.debate)
        if self.unavailable_reason is None:
            self.rankings = list(TeamMotionRanking.objects.filter(debate_team__debate=self.debate))

    def get_team_label(self, debate_team, index):
        if self.debate.sides_confirmed:
            return get_side_name(self.tournament, debate_team.side, 'full').title()
        return _("Team %(number)d") % {'number': index + 1}

    @property
    def own_ranking(self):
        return next((r for r in self.rankings if r.debate_team_id == self.debate_team.id), None)

    @property
    def locked(self):
        return any(r.locked for r in self.rankings)

    def get(self, request, *args, **kwargs):
        self.populate_objects()
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self.populate_objects()
        if self.unavailable_reason is not None:
            messages.error(request, self.unavailable_reason)
            return HttpResponseRedirect(self.get_success_url())
        if self.locked:
            messages.error(request, _("Both teams have already submitted, so the rankings can no longer be changed."))
            return HttpResponseRedirect(self.get_success_url())
        return super().post(request, *args, **kwargs)

    def get_form(self, form_class=None):
        if self.unavailable_reason is not None or self.locked:
            return None
        return super().get_form(form_class)

    def get_form_class(self):
        return TeamMotionRankingForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['round_motions'] = self.round.roundmotion_set.select_related('motion').order_by('seq')
        own = self.own_ranking
        if own is not None:
            kwargs['initial'] = {'preferred_motion': own.preferred_motion_id, 'vetoed_motion': own.vetoed_motion_id}
        return kwargs

    def form_valid(self, form):
        try:
            submit_team_ranking(self.debate_team, form.cleaned_data['preferred_motion'].motion,
                form.cleaned_data['vetoed_motion'].motion, submitter=self.object)
        except RankingsLockedError:
            messages.error(self.request, _("The other team submitted first and the rankings are now locked."))
        else:
            messages.success(self.request, _("Thanks, %(name)s! Your team's motion ranking has been recorded.") % {
                'name': self.object.name})
        return HttpResponseRedirect(self.get_success_url())

    def get_success_url(self):
        return reverse_tournament('motions-team-ranking', self.tournament, kwargs={'url_key': self.object.url_key})

    def get_ranking_display(self, ranking, round_motions):
        middle = [rm.seq for rm in round_motions
                  if rm.motion_id not in (ranking.preferred_motion_id, ranking.vetoed_motion_id)]
        seqs = {rm.motion_id: rm.seq for rm in round_motions}
        return ([{'seq': seqs.get(ranking.preferred_motion_id), 'label': _("Preferred")}] +
                [{'seq': seq, 'label': ''} for seq in middle] +
                [{'seq': seqs.get(ranking.vetoed_motion_id), 'label': _("Vetoed")}])

    def get_context_data(self, **kwargs):
        kwargs['team'] = self.object.team
        kwargs['unavailable_reason'] = self.unavailable_reason
        kwargs['private_url_index'] = reverse_tournament('privateurls-person-index', self.tournament,
            kwargs={'url_key': self.object.url_key})
        if self.unavailable_reason is None:
            submitted = {r.debate_team_id for r in self.rankings}
            round_motions = list(self.round.roundmotion_set.select_related('motion').order_by('seq'))
            kwargs['ranking_round'] = self.round
            kwargs['round_motions'] = round_motions
            kwargs['team_statuses'] = [{
                'debate_team_id': dt.id,
                'label': self.get_team_label(dt, i),
                'team': dt.team.short_name,
                'own': dt.id == self.debate_team.id,
                'submitted': dt.id in submitted,
            } for i, dt in enumerate(self.debate_teams)]
            kwargs['locked'] = self.locked
            own = self.own_ranking
            kwargs['own_ranking'] = own
            kwargs['debate_id'] = self.debate.id
            if self.locked:
                kwargs['debated_round_motion'] = next(
                    (rm for rm in round_motions if rm.motion_id == self.rankings[0].debated_motion_id), None)
                kwargs['coin_toss'] = self.rankings[0].coin_toss
                rankings = {r.debate_team_id: r for r in self.rankings}
                kwargs['team_rankings'] = [{
                    'label': self.get_team_label(dt, i),
                    'team': dt.team.short_name,
                    'own': dt.id == self.debate_team.id,
                    'ranking': self.get_ranking_display(rankings[dt.id], round_motions),
                } for i, dt in enumerate(self.debate_teams) if dt.id in rankings]
            elif own is not None:
                kwargs['ranking_display'] = self.get_ranking_display(own, round_motions)
        return super().get_context_data(**kwargs)
