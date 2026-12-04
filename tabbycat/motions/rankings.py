import random

from django.db import transaction
from django.utils.translation import gettext as _

from draw.models import DebateTeam
from draw.types import DebateSide

from .models import TeamMotionRanking


class RankingsLockedError(Exception):
    pass


def team_rankings_enabled(tournament):
    return (tournament.pref('enable_motions') and
            tournament.pref('motion_vetoes_enabled') and
            tournament.pref('team_motion_rankings') and
            tournament.pref('teams_in_debate') == 2)


def get_ranking_unavailable_reason(debate):
    rd = debate.round
    if not rd.draw_released_for_public:
        return _("The draw for this round hasn't been released yet.")
    if not rd.motions_released:
        return _("The motions for this round haven't been released yet.")
    if rd.roundmotion_set.count() < 3:
        return _("This round needs at least three motions for teams to rank them.")
    if debate.debateteam_set.filter(side=DebateSide.BYE).exists():
        return _("Your team has a bye this round.")
    return None


def select_debated_motion(motion_ids, choices, rng=random):
    vetoed = {vetoed_id for _preferred, vetoed_id in choices}
    remaining = [m for m in motion_ids if m not in vetoed]
    if not remaining:
        raise ValueError("Every motion was vetoed")
    if len(remaining) == 1:
        return remaining[0], False

    preferred = {preferred_id for preferred_id, _vetoed in choices}
    if len(preferred) == 1 and preferred <= set(remaining):
        return preferred.pop(), False

    return rng.choice(remaining), True


def submit_team_ranking(debate_team, preferred_motion, vetoed_motion, submitter=None, rng=random):
    debate = debate_team.debate
    with transaction.atomic():
        # Serialise both teams' submissions so only one can be second
        list(DebateTeam.objects.select_for_update().filter(debate=debate))

        existing = list(TeamMotionRanking.objects.filter(debate_team__debate=debate))
        if any(v.locked for v in existing):
            raise RankingsLockedError()

        ranking, _created = TeamMotionRanking.objects.update_or_create(
            debate_team=debate_team,
            defaults=dict(preferred_motion=preferred_motion, vetoed_motion=vetoed_motion, submitter=submitter),
        )

        rankings = list(TeamMotionRanking.objects.filter(debate_team__debate=debate))
        if len(rankings) == debate.debateteam_set.count():
            motion_ids = list(debate.round.roundmotion_set.order_by('seq').values_list('motion_id', flat=True))
            motion_id, coin_toss = select_debated_motion(
                motion_ids, [(v.preferred_motion_id, v.vetoed_motion_id) for v in rankings], rng=rng)
            TeamMotionRanking.objects.filter(debate_team__debate=debate).update(
                debated_motion_id=motion_id, coin_toss=coin_toss)
            ranking.refresh_from_db()

    return ranking


def get_locked_team_rankings(debate):
    rankings = TeamMotionRanking.objects.filter(
        debate_team__debate=debate, debated_motion__isnull=False,
    ).select_related('debate_team')
    return {r.debate_team.side: r for r in rankings}
