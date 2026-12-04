from dataclasses import dataclass

from contracts import BusinessError, Unavailable, transaction
from paper.mount import MountIdentity, matches_mount
from recipes.receipt import amendment_result


@dataclass(frozen=True, slots=True)
class RecipeStatus:
    state: str
    mount: MountIdentity
    recipe: dict
    verified_sequence: int
    verified_dose: list[int]
    amendment: dict | None
    artifact_id: str | None

    def as_payload(self):
        return {'state': self.state, 'mount': self.mount.as_payload(), 'recipe': self.recipe,
                'verified_sequence': self.verified_sequence, 'verified_dose': self.verified_dose,
                'amendment': self.amendment, 'artifact_id': self.artifact_id}


def _find_amendment(store, paper_id, operation_id):
    if operation_id is None:
        return store.get_latest(paper_id)
    entry = store.get_amendment(operation_id)
    if entry is None or entry['request']['mount']['paper_id'] != paper_id:
        raise BusinessError('amendment_not_found', 404)
    return entry


def get_status(store, register, amendments, lamp, paper_id, operation_id):
    initial = register.get_paper(paper_id)
    _find_amendment(store, paper_id, operation_id)
    amendments.reconcile_pending(paper_id)
    try:
        snapshot = lamp.read_snapshot(paper_id)
    except Unavailable:
        snapshot = None
    except BusinessError as error:
        if error.code != 'lamp_paper_not_found':
            raise
        snapshot = None

    with transaction(store.db):
        paper = register.get_paper(paper_id)
        if (snapshot is not None and matches_mount(initial['mount'], snapshot.mount)
                and matches_mount(paper['mount'], snapshot.mount)):
            store.record_verified_dose(paper_id, snapshot.sequence, snapshot.dose)
        recipe = store.get_current_recipe(paper_id)
        sequence, dose = store.get_verified_progress(paper_id)
        entry = _find_amendment(store, paper_id, operation_id)
        original = None if entry is None else amendment_result(entry)
        return RecipeStatus(paper['state'], paper['mount'], recipe, sequence, dose, original,
                            paper['artifact_id']).as_payload()
