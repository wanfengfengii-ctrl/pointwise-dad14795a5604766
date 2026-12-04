from dataclasses import dataclass

from contracts import BusinessError, dose_pair
from recipes.freeze import revision_payload


@dataclass(frozen=True, slots=True)
class AmendReceipt:
    operation_id: str
    paper_id: str
    recipe_id: str
    at_sequence: int
    dose: tuple[int, int]

    def as_payload(self):
        return {'receipt_id': f'amend-receipt:{self.operation_id}',
                'operation_id': self.operation_id, 'paper_id': self.paper_id,
                'recipe_id': self.recipe_id, 'at_sequence': self.at_sequence, 'dose': list(self.dose)}


def amendment_result(entry):
    if entry['result'] is not None:
        return entry['result']
    request = entry['request']
    return {'state': 'pending', 'operation_id': request['operation_id'],
            'paper_id': request['mount']['paper_id'], 'target': request['target'],
            'outcome': None, 'receipt': None}


def settle_amendment(store, entry, outcome):
    pending = amendment_result(entry)
    if pending['state'] != 'pending' or not isinstance(outcome, dict):
        return pending
    request = entry['request']
    if outcome.get('request') != request:
        return pending
    state, sequence = outcome.get('state'), outcome.get('at_sequence')
    if type(sequence) is not int or sequence < 0:
        return pending
    try:
        dose = dose_pair(outcome.get('dose'), 'dose')
    except BusinessError:
        return pending
    base = store.get_current_recipe(pending['paper_id'])
    if base['recipe_id'] != request['base_recipe_id']:
        return pending

    if state == 'accepted':
        expected = revision_payload(base, pending['operation_id'], request['target'])
        if outcome.get('recipe') != expected or outcome.get('reason') is not None:
            return pending
        receipt = AmendReceipt(pending['operation_id'], pending['paper_id'],
                               expected['recipe_id'], sequence, dose).as_payload()
    elif state == 'rejected':
        if outcome.get('recipe') != base or outcome.get('reason') != 'unreachable_target':
            return pending
        receipt = None
    else:
        return pending

    result = {**pending, 'state': state, 'outcome': outcome, 'receipt': receipt}
    return store.settle_amendment(request, result)
