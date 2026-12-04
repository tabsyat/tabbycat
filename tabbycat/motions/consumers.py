from channels.generic.websocket import JsonWebsocketConsumer

from tournaments.mixins import TournamentWebsocketMixin

from .rankings import ranking_group_name, RANKING_GROUP_PREFIX


class TeamMotionRankingConsumer(TournamentWebsocketMixin, JsonWebsocketConsumer):
    group_prefix = RANKING_GROUP_PREFIX

    def group_name(self):
        return ranking_group_name(self.tournament.slug, self.scope["url_route"]["kwargs"]["debate_id"])
