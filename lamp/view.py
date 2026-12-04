from dataclasses import dataclass

from contracts import BusinessError
from lamp.dose import sum_dose
from paper.mount import MountIdentity


@dataclass(frozen=True, slots=True)
class LampSnapshot:
    mount: MountIdentity
    recipe: dict
    flashes: list[dict]
    dose: tuple[int, int]
    sequence: int

    def as_payload(self):
        return {'mount': self.mount.as_payload(), 'recipe': self.recipe,
                'flashes': self.flashes, 'dose': list(self.dose), 'sequence': self.sequence}

    @classmethod
    def from_payload(cls, body):
        return cls(MountIdentity.from_payload(body['mount']), body['recipe'],
                   body['flashes'], tuple(body['dose']), body['sequence'])


def read_snapshot(journal, paper_id):
    with journal.unit_of_work(writing=False):
        state = journal.get_mount_state(paper_id)
        if state is None:
            raise BusinessError('lamp_paper_not_found', 404)
        flashes = journal.list_flashes(paper_id)
        return LampSnapshot(state['mount'], state['recipe'], flashes, sum_dose(flashes), len(flashes))


def lookup_outcome(journal, kind, operation_id):
    if kind not in ('flash', 'amend'):
        raise BusinessError('invalid_operation_kind', 400)
    entry = journal.lookup_operation(kind, operation_id)
    return None if entry is None else entry['result']
