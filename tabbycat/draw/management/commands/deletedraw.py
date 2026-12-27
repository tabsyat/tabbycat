from django.core.management.base import CommandError
from django.db.models import ProtectedError

from utils.management.base import RoundCommand

from ...dbutils import delete_round_draw


class Command(RoundCommand):

    help = "Deletes all debates in a round (or rounds)."
    confirm_round_destruction = "delete ALL DEBATES"

    def handle_round(self, round, **options):
        self.stdout.write("Deleting all debates in round '{}'...".format(round.name))
        try:
            delete_round_draw(round)
        except ProtectedError as e:
            raise CommandError("There are already scores or feedback from adjudicators in round '{}'. "
                "Delete those ballots and feedback first.".format(round.name)) from e
