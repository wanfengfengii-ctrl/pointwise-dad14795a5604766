from dataclasses import dataclass

from contracts import BusinessError, identifier
from lamp.dose import apply_mask, can_complete, sum_dose
from paper.mount import MountIdentity, matches_mount


@dataclass(frozen=True, slots=True)
class FlashCommand:
    operation_id: str
    mount: MountIdentity
    mask: str
    recipe_id: str | None

    @classmethod
    def from_payload(cls, body, *, local=False):
        operation_id = identifier(body.get('operation_id'), 'operation_id')
        mount = MountIdentity.from_payload(body.get('mount'))
        mask = identifier(body.get('mask'), 'mask')
        if local and 'recipe_id' in body:
            raise BusinessError('unexpected_local_recipe', 400)
        recipe_id = None if local else identifier(body.get('recipe_id'), 'recipe_id')
        return cls(operation_id, mount, mask, recipe_id)

    def as_payload(self):
        return {'operation_id': self.operation_id, 'mount': self.mount.as_payload(),
                'mask': self.mask, 'recipe_id': self.recipe_id}


@dataclass(frozen=True, slots=True)
class FlashResult:
    operation_id: str
    reason: str | None = None
    flash: dict | None = None

    def as_payload(self):
        if self.flash is None:
            return {'state': 'rejected', 'operation_id': self.operation_id, 'reason': self.reason}
        return {'state': 'flashed', **self.flash}


def _first_flash(journal, command):
    state = journal.get_mount_state(command.mount.paper_id)
    if state is None:
        return FlashResult(command.operation_id, 'paper_not_on_lamp')
    if not matches_mount(state['mount'], command.mount):
        return FlashResult(command.operation_id, 'mount_mismatch')
    active = state['recipe']
    if command.recipe_id is not None and command.recipe_id != active['recipe_id']:
        return FlashResult(command.operation_id, 'stale_recipe')
    mask = next((mask for mask in active['masks'] if mask['name'] == command.mask), None)
    if mask is None:
        return FlashResult(command.operation_id, 'mask_not_approved')

    flashes = journal.list_flashes(command.mount.paper_id)
    candidate = apply_mask(sum_dose(flashes), mask['increment'])
    if not can_complete(active, candidate):
        return FlashResult(command.operation_id, 'unreachable_remaining')

    sequence = len(flashes) + 1
    flash = {'operation_id': command.operation_id,
             'flash_id': f'flash:{command.mount.mount_id}:{sequence}',
             'mount': command.mount.as_payload(), 'sequence': sequence,
             'source': 'local' if command.recipe_id is None else 'remote',
             'mask': mask['name'], 'mask_batch_id': mask['batch_id'],
             'increment': mask['increment'], 'dose': list(candidate), 'recipe': active}
    journal.append_flash(command.mount.paper_id, flash)
    return FlashResult(command.operation_id, flash=flash)


def accept_flash(journal, command):
    request = command.as_payload()
    with journal.unit_of_work():
        original = journal.lookup_operation('flash', command.operation_id)
        if original is not None:
            if original['request'] != request:
                raise BusinessError('flash_parameters_conflict')
            return original['result']

        result = _first_flash(journal, command).as_payload()
        journal.record_outcome('flash', command.operation_id, request, result)
        return result
