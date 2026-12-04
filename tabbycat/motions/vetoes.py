"""Motion vetoes submitted by teams through their private URLs.

Each team picks one motion it prefers and one it vetoes. Nothing is shown to
either team until both have submitted; the second submission locks the vetoes
and decides the debated motion:

- vetoed motions are removed;
- if one motion is left, that is the debated motion;
- if more are left and both teams prefer the same one of them, that one;
- otherwise one of the remaining motions is picked at random (a coin toss when
  both teams vetoed the same motion out of three).
"""

import random

from django.db import transaction
from django.utils.translation import gettext as _

from draw.models import DebateTeam
from draw.types import DebateSide

from .models import TeamMotionVeto


class VetoesLockedError(Exception):
    pass


def team_vetoes_enabled(tournament):
    return (tournament.pref('motion_vetoes_enabled') and
            tournament.pref('team_motion_vetoes') and
            tournament.pref('teams_in_debate') == 2)


def get_veto_unavailable_reason(debate):
    """Returns None if teams in this debate can submit vetoes, or else a
    message saying why not."""
    rd = debate.round
    if not rd.draw_released_for_public:
        return _("The draw for this round hasn't been released yet.")
    if not rd.motions_released:
        return _("The motions for this round haven't been released yet.")
    if rd.roundmotion_set.count() < 3:
        return _("This round needs at least three motions for teams to veto one each.")
    if debate.debateteam_set.filter(side=DebateSide.BYE).exists():
        return _("Your team has a bye this round.")
    return None


def select_debated_motion(motion_ids, choices, rng=random):
    """Decides the debated motion.

    `motion_ids` is the list of the round's motion IDs; `choices` is a list of
    (preferred_id, vetoed_id) pairs, one per team. Returns a tuple
    (motion_id, coin_toss)."""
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


def submit_team_veto(debate_team, preferred_motion, vetoed_motion, submitter=None, rng=random):
    """Saves a team's choice and, if it is the second team to submit, locks
    the vetoes and decides the debated motion. Raises VetoesLockedError if the
    vetoes for this debate are already locked."""
    debate = debate_team.debate
    with transaction.atomic():
        # Lock both teams' rows so two simultaneous submissions can't both
        # think they were the first.
        list(DebateTeam.objects.select_for_update().filter(debate=debate))

        existing = list(TeamMotionVeto.objects.filter(debate_team__debate=debate))
        if any(v.locked for v in existing):
            raise VetoesLockedError()

        veto, _created = TeamMotionVeto.objects.update_or_create(
            debate_team=debate_team,
            defaults=dict(preferred_motion=preferred_motion, vetoed_motion=vetoed_motion, submitter=submitter),
        )

        vetoes = list(TeamMotionVeto.objects.filter(debate_team__debate=debate))
        if len(vetoes) == debate.debateteam_set.count():
            motion_ids = list(debate.round.roundmotion_set.order_by('seq').values_list('motion_id', flat=True))
            motion_id, coin_toss = select_debated_motion(
                motion_ids, [(v.preferred_motion_id, v.vetoed_motion_id) for v in vetoes], rng=rng)
            TeamMotionVeto.objects.filter(debate_team__debate=debate).update(
                debated_motion_id=motion_id, coin_toss=coin_toss)
            veto.refresh_from_db()

    return veto


def get_locked_team_vetoes(debate):
    """Returns a dict {side: TeamMotionVeto} if both teams have submitted, or
    an empty dict otherwise."""
    vetoes = TeamMotionVeto.objects.filter(
        debate_team__debate=debate, debated_motion__isnull=False,
    ).select_related('debate_team')
    return {v.debate_team.side: v for v in vetoes}
