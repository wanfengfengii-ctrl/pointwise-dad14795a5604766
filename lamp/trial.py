"""Trial-paper controller binding, takeover coordination and flash custody.

The synthetic lamp controller is the single shared surface that both the main
and the replacement station talk to.  Its opaque register carries the trial
state while its pulse trace is the authoritative real-flash history: a flash
that lost its reply is still present on the controller and is re-adopted by
whichever station replays the same operation rather than emitted twice.
"""

from contracts import BusinessError, Unavailable, dose_pair, identifier, object_value
from lamp.http import request_json


class ControllerLink:
    def __init__(self, origin):
        self.origin = origin

    def read(self, controller_id):
        return request_json(self.origin, '/read', {'controller_id': controller_id})

    def apply(self, controller_id, expected_revision, record, pulse=None):
        body = {'controller_id': controller_id,
                'expected_revision': expected_revision, 'record': record}
        if pulse is not None:
            body['pulse'] = pulse
        return request_json(self.origin, '/apply', body)


def new_record(controller_id, mount, recipe_id):
    return {'schema': 'trial-controller/v1', 'controller_id': controller_id,
            'paper_id': mount.paper_id, 'mount_id': mount.mount_id, 'face': mount.face,
            'recipe_id': recipe_id, 'prepared': None, 'takeover': None, 'sealed': False}


def parse_record(value):
    record = object_value(value, 'record')
    if record.get('schema') != 'trial-controller/v1':
        raise BusinessError('controller_record_unknown', 409)
    for field in ('controller_id', 'paper_id', 'mount_id', 'face', 'recipe_id', 'sealed'):
        if field not in record:
            raise BusinessError('controller_record_malformed', 409)
    if not isinstance(record['sealed'], bool):
        raise BusinessError('controller_record_malformed', 409)
    return record


def parse_prepared(record):
    prepared = record.get('prepared')
    if prepared is None:
        return None
    prepared = object_value(prepared, 'prepared')
    for field in ('operation_id', 'mask', 'station_id', 'recipe_id'):
        identifier(prepared.get(field), f'prepared_{field}')
    increment = dose_pair(prepared.get('increment'), 'prepared_increment')
    if increment == (0, 0):
        raise BusinessError('controller_record_malformed', 409)
    object_value(prepared.get('request'), 'prepared_request')
    return prepared


def parse_takeover(record):
    takeover = record.get('takeover')
    if takeover is None:
        return None
    takeover = object_value(takeover, 'takeover')
    for field in ('takeover_id', 'station_id'):
        identifier(takeover.get(field), f'takeover_{field}')
    sequence = takeover.get('at_sequence')
    if type(sequence) is not int or sequence < 0:
        raise BusinessError('controller_record_malformed', 409)
    return takeover


def read_trial(link, controller_id):
    try:
        snapshot = link.read(controller_id)
    except Unavailable:
        raise BusinessError('controller_unavailable', 503)
    if snapshot['record'] is None:
        return None, snapshot
    return parse_record(snapshot['record']), snapshot


def pulse_evidence(flash_fields, request):
    return {'operation_id': flash_fields['operation_id'], 'flash_id': flash_fields['flash_id'],
            'paper_id': flash_fields['mount']['paper_id'], 'mount_id': flash_fields['mount']['mount_id'],
            'face': flash_fields['mount']['face'], 'mask': flash_fields['mask'],
            'mask_batch_id': flash_fields['mask_batch_id'], 'increment': flash_fields['increment'],
            'source': flash_fields['source'],
            'recipe_id': flash_fields['recipe']['recipe_id'],
            'dose': list(flash_fields['dose']), 'sequence': flash_fields['sequence'],
            'request': request}
