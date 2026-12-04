from dataclasses import dataclass

from contracts import BusinessError, dose_pair, identifier
from lamp.dose import can_complete, sum_dose
from paper.mount import MountIdentity, matches_mount
from recipes.freeze import revision_payload


@dataclass(frozen=True, slots=True)
class ActivationOutcome:
    request: dict
    state: str
    recipe: dict
    dose: tuple[int, int]
    at_sequence: int
    reason: str | None

    def as_payload(self):
        return {'request': self.request, 'state': self.state, 'recipe': self.recipe,
                'dose': list(self.dose), 'at_sequence': self.at_sequence, 'reason': self.reason}


def confirm_initial_recipe(journal, mount, recipe):
    with journal.unit_of_work():
        existing = journal.get_mount_state(mount.paper_id)
        if existing is None:
            if not can_complete(recipe, (0, 0)):
                raise BusinessError('unreachable_initial_recipe', 422)
            journal.record_mount(mount, recipe)
        elif (not matches_mount(existing['mount'], mount)
              or existing['initial_recipe'] != recipe):
            raise BusinessError('initial_mount_conflict')
    return {'state': 'confirmed', 'mount': mount.as_payload(), 'recipe': recipe, 'dose': [0, 0]}


def accept_amendment(journal, body):
    mount = MountIdentity.from_payload(body.get('mount'))
    operation_id = identifier(body.get('operation_id'), 'operation_id')
    base_recipe_id = identifier(body.get('base_recipe_id'), 'base_recipe_id')
    target = dose_pair(body.get('target'), 'target')
    request = {'mount': mount.as_payload(), 'operation_id': operation_id,
               'base_recipe_id': base_recipe_id, 'target': list(target)}
    with journal.unit_of_work():
        original = journal.lookup_operation('amend', operation_id)
        if original is not None:
            if original['request'] != request:
                raise BusinessError('amendment_parameters_conflict')
            return original['result']

        state = journal.get_mount_state(mount.paper_id)
        if state is None or not matches_mount(state['mount'], mount):
            raise BusinessError('mount_mismatch')
        active = state['recipe']
        if active['recipe_id'] != base_recipe_id:
            raise BusinessError('amendment_base_inactive')
        flashes = journal.list_flashes(mount.paper_id)
        actual = sum_dose(flashes)
        proposed = revision_payload(active, operation_id, target)
        if can_complete(proposed, actual):
            journal.set_active_recipe(mount.paper_id, proposed)
            outcome = ActivationOutcome(request, 'accepted', proposed, actual, len(flashes), None)
        else:
            outcome = ActivationOutcome(request, 'rejected', active, actual, len(flashes),
                                        'unreachable_target')
        result = outcome.as_payload()
        journal.record_outcome('amend', operation_id, request, result)
        return result
