from dataclasses import dataclass

from contracts import BusinessError, Unavailable, dose_pair, identifier, transaction
from recipes.receipt import amendment_result, settle_amendment


@dataclass(frozen=True, slots=True)
class AmendRequest:
    paper_id: str
    operation_id: str
    target: tuple[int, int]

    @classmethod
    def from_payload(cls, body):
        return cls(identifier(body.get('paper_id'), 'paper_id'),
                   identifier(body.get('operation_id'), 'operation_id'),
                   dose_pair(body.get('target'), 'target'))

    def matches(self, recorded):
        return (recorded['mount']['paper_id'] == self.paper_id
                and recorded['target'] == list(self.target))

    def for_lamp(self, mount, base):
        return {'mount': mount.as_payload(), 'operation_id': self.operation_id,
                'base_recipe_id': base['recipe_id'], 'target': list(self.target)}


class AmendService:
    def __init__(self, store, register, lamp):
        self.store = store
        self.register = register
        self.lamp = lamp

    def _receive(self, operation_id, outcome):
        with transaction(self.store.db):
            current = self.store.get_amendment(operation_id)
            return settle_amendment(self.store, current, outcome)

    def submit(self, request):
        with transaction(self.store.db):
            entry = self.store.get_amendment(request.operation_id)
            if entry is not None:
                if not request.matches(entry['request']):
                    raise BusinessError('amendment_parameters_conflict')
                if entry['result'] is not None:
                    return entry['result']
            else:
                paper = self.register.get_mounted(request.paper_id)
                if self.store.get_pending(request.paper_id) is not None:
                    raise BusinessError('another_amendment_pending')
                base = self.store.get_current_recipe(request.paper_id)
                entry = self.store.record_pending(request.for_lamp(paper['mount'], base))

        try:
            outcome = self.lamp.submit_amendment(entry['request'])
        except Unavailable:
            outcome = None
        return self._receive(request.operation_id, outcome)

    def reconcile_pending(self, paper_id):
        entry = self.store.get_pending(paper_id)
        if entry is None:
            return None
        operation_id = entry['request']['operation_id']
        try:
            outcome = self.lamp.lookup_outcome('amend', operation_id)
        except Unavailable:
            outcome = None
        return self._receive(operation_id, outcome)
