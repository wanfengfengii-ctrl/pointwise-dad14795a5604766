"""Trial-paper custody: controller-bound mounts, one-time takeover and flashes.

All cross-station truth lives on the shared synthetic controller.  A station's
own job database only mirrors what the controller already fixed, so a
replacement booted from an older backup can adopt pulses the main station
emitted after the backup instead of emitting them again.
"""

from contracts import BusinessError, Unavailable, identifier
from lamp.dose import apply_mask, can_complete
from lamp.trial import (new_record, parse_prepared, parse_record,
                        parse_takeover, pulse_evidence, read_trial)
from paper.mount import MountIdentity, matches_mount


# ---------------------------------------------------------------------------
# Controller apply with optimistic revision retries
# ---------------------------------------------------------------------------

def _apply_with_retry(link, controller_id, snapshot, build_record, on_conflict, pulse=None):
    """Apply, rebuilding the candidate record from each fresh snapshot on conflict.

    The conflict callback returns True when the latest snapshot still permits a
    retry (the loop then re-applies); it raises when the change forbids it.
    A False return hands the current snapshot back without another write.
    """
    current = snapshot
    for _ in range(4):
        parsed = parse_record(current['record']) if current['record'] is not None else None
        record = build_record(parsed)
        try:
            return link.apply(controller_id, current['revision'], record, pulse)
        except BusinessError as error:
            if error.code != 'controller_revision_conflict':
                raise
            current = link.read(controller_id)
            if not on_conflict(current):
                return current
    raise BusinessError('controller_revision_conflict')


def _apply_new(link, controller_id, snapshot, record):
    def on_conflict(current):
        if current['record'] is None:
            raise BusinessError('controller_revision_conflict')
        existing = parse_record(current['record'])
        if (existing['paper_id'] == record['paper_id'] and existing['mount_id'] == record['mount_id']
                and existing['face'] == record['face']
                and existing['recipe_id'] == record['recipe_id']):
            return False
        raise BusinessError('controller_binding_conflict')

    return _apply_with_retry(link, controller_id, snapshot, lambda current: record, on_conflict)


# ---------------------------------------------------------------------------
# Mount binding
# ---------------------------------------------------------------------------

def confirm_trial_mount(journal, link, mount, recipe, controller_id):
    with journal.unit_of_work():
        existing = journal.get_mount_state(mount.paper_id)
        if existing is not None:
            if not matches_mount(existing['mount'], mount):
                raise BusinessError('initial_mount_conflict')
            if existing['initial_recipe'] != recipe:
                raise BusinessError('initial_mount_conflict')
            if existing['controller_id'] != controller_id:
                raise BusinessError('controller_binding_conflict')
            return {'state': 'confirmed', 'mount': mount.as_payload(), 'recipe': recipe,
                    'dose': [0, 0], 'controller_id': controller_id}

        record, snapshot = read_trial(link, controller_id)
        if record is not None:
            if (record['paper_id'] != mount.paper_id or record['mount_id'] != mount.mount_id
                    or record['face'] != mount.face or record['recipe_id'] != recipe['recipe_id']):
                raise BusinessError('controller_binding_conflict')
        else:
            record = new_record(controller_id, mount, recipe['recipe_id'])
            snapshot = _apply_new(link, controller_id, snapshot, record)
            record = parse_record(snapshot['record'])

        if not can_complete(recipe, (0, 0)):
            raise BusinessError('unreachable_initial_recipe', 422)
        journal.record_mount(mount, recipe, controller_id)
    return {'state': 'confirmed', 'mount': mount.as_payload(), 'recipe': recipe,
            'dose': [0, 0], 'controller_id': controller_id}


# ---------------------------------------------------------------------------
# Reconstructing a real flash from a controller pulse
# ---------------------------------------------------------------------------

def _flash_from_event(journal, paper_id, record, event, state):
    evidence = event.get('evidence')
    if not isinstance(evidence, dict) or evidence.get('paper_id') != paper_id:
        raise BusinessError('controller_evidence_mismatch', 409)
    if evidence.get('sequence') != event['sequence']:
        raise BusinessError('controller_evidence_mismatch', 409)
    recipe = state['recipe']
    if evidence.get('recipe_id') != recipe['recipe_id']:
        raise BusinessError('flash_recipe_conflict', 409)
    mask = next((entry for entry in recipe['masks'] if entry['name'] == evidence.get('mask')), None)
    if mask is None:
        raise BusinessError('controller_evidence_mismatch', 409)
    increment = list(mask['increment'])
    if evidence.get('increment') != increment:
        raise BusinessError('controller_evidence_mismatch', 409)
    if evidence.get('mask_batch_id') != mask['batch_id']:
        raise BusinessError('controller_evidence_mismatch', 409)
    mount = state['mount']
    if evidence.get('mount_id') != mount.mount_id or evidence.get('face') != mount.face:
        raise BusinessError('controller_evidence_mismatch', 409)
    source = evidence.get('source', 'remote')
    if source not in ('local', 'remote'):
        raise BusinessError('controller_evidence_mismatch', 409)
    stored_request = evidence.get('request')
    if not isinstance(stored_request, dict) or stored_request.get('operation_id') != evidence['operation_id']:
        raise BusinessError('controller_evidence_mismatch', 409)
    flash = {'operation_id': evidence['operation_id'],
             'flash_id': evidence['flash_id'],
             'mount': mount.as_payload(), 'sequence': event['sequence'], 'source': source,
             'mask': mask['name'], 'mask_batch_id': mask['batch_id'],
             'increment': increment, 'dose': list(evidence['dose']), 'recipe': recipe,
             'controller_id': record['controller_id'], 'station_id': event['station_id']}
    expected_flash_id = f'flash:{mount.mount_id}:{event["sequence"]}'
    if flash['flash_id'] != expected_flash_id:
        raise BusinessError('controller_evidence_mismatch', 409)
    return flash, stored_request


def _record_flash_outcome(journal, operation_id, command_request, flash):
    paper_id = flash['mount']['paper_id']
    sequence = flash['sequence']
    if journal.get_flash(paper_id, sequence) is None:
        journal.append_flash(paper_id, flash)
    existing = journal.lookup_operation('flash', operation_id)
    if existing is None:
        journal.record_outcome('flash', operation_id, command_request,
                               {'state': 'flashed', **flash})
        return flash
    if existing['request'] != command_request:
        raise BusinessError('flash_parameters_conflict')
    return existing['result']


def reconcile(journal, link, controller_id):
    """Mirror every controller pulse not yet present in this job database."""
    record, snapshot = read_trial(link, controller_id)
    if record is None:
        raise BusinessError('controller_binding_conflict')
    state = journal.get_mount_state(record['paper_id'])
    if state is None or not matches_mount(state['mount'].as_payload(), {
            'paper_id': record['paper_id'], 'mount_id': record['mount_id'],
            'face': record['face']}) or state['controller_id'] != controller_id:
        raise BusinessError('controller_binding_conflict')
    flashes = journal.list_flashes(record['paper_id'])
    known = {flash['sequence'] for flash in flashes}
    dose = (0, 0)
    adopted = []
    for event in snapshot['events']:
        if event['sequence'] in known:
            local = journal.get_flash(record['paper_id'], event['sequence'])
            if (local['operation_id'] != event['evidence']['operation_id']
                    or local['station_id'] != event['station_id']):
                raise BusinessError('controller_evidence_mismatch', 409)
        else:
            flash, stored_request = _flash_from_event(
                journal, record['paper_id'], record, event, state)
            flashes.append(flash)
            adopted.append(flash)
            _record_flash_outcome(journal, flash['operation_id'], stored_request, flash)
        dose = apply_mask(dose, event['increment'])
    flashes.sort(key=lambda flash: flash['sequence'])
    takeover = parse_takeover(record)
    return {'record': record, 'snapshot': snapshot, 'state': state, 'flashes': flashes,
            'dose': dose, 'sequence': len(flashes), 'takeover': takeover, 'adopted': adopted}


def _is_active_station(station_id, view):
    takeover = view['takeover']
    # Before takeover every mounted station serves the trial; afterwards only
    # the replacement station recorded on the controller may emit.
    return takeover is None or takeover['station_id'] == station_id


# ---------------------------------------------------------------------------
# Takeover
# ---------------------------------------------------------------------------

def takeover(journal, link, station_id, body):
    mount = MountIdentity.from_payload(body.get('mount'))
    controller_id = identifier(body.get('controller_id'), 'controller_id')
    takeover_id = identifier(body.get('takeover_id'), 'takeover_id')
    request = {'mount': mount.as_payload(), 'controller_id': controller_id,
               'takeover_id': takeover_id}

    with journal.unit_of_work():
        state = journal.get_mount_state(mount.paper_id)
        if state is None:
            raise BusinessError('lamp_paper_not_found', 404)
        if not matches_mount(state['mount'], mount):
            raise BusinessError('mount_mismatch')
        if state['controller_id'] is None:
            raise BusinessError('controller_not_bound', 400)
        if state['controller_id'] != controller_id:
            raise BusinessError('controller_binding_conflict')

        local = journal.get_takeover(mount.paper_id)
        record, snapshot = read_trial(link, controller_id)
        if record is None:
            raise BusinessError('controller_binding_conflict')
        if (record['paper_id'] != mount.paper_id or record['mount_id'] != mount.mount_id
                or record['face'] != mount.face):
            raise BusinessError('controller_binding_conflict')

        fixed = parse_takeover(record)
        if fixed is not None:
            if fixed['takeover_id'] != takeover_id or local is None \
                    or local['takeover_id'] != takeover_id:
                raise BusinessError('takeover_conflict')
            return local
        if local is not None:
            raise BusinessError('takeover_conflict')
        if record.get('sealed'):
            raise BusinessError('paper_sealed')

        at_sequence = len(snapshot['events'])
        payload = {'state': 'taken_over', 'mount': mount.as_payload(),
                   'controller_id': controller_id, 'takeover_id': takeover_id,
                   'station_id': station_id, 'at_sequence': at_sequence}
        def build_updated(current):
            return {**current,
                    'takeover': {'takeover_id': takeover_id, 'station_id': station_id,
                                 'at_sequence': at_sequence}}

        def on_conflict(current):
            other = parse_takeover(parse_record(current['record']))
            if other is not None and other['takeover_id'] == takeover_id:
                return False
            raise BusinessError('takeover_conflict')

        new_snapshot = _apply_with_retry(link, controller_id, snapshot, build_updated, on_conflict)
        fixed = parse_takeover(parse_record(new_snapshot['record']))
        if fixed is None or fixed['takeover_id'] != takeover_id:
            raise BusinessError('takeover_conflict')
        journal.record_takeover(payload)
    return payload


# ---------------------------------------------------------------------------
# Trial flash
# ---------------------------------------------------------------------------

def trial_flash(journal, link, station_id, command):
    request = command.as_payload()
    with journal.unit_of_work():
        state = journal.get_mount_state(command.mount.paper_id)
        if state is None:
            return {'state': 'rejected', 'operation_id': command.operation_id,
                    'reason': 'paper_not_on_lamp'}
        if not matches_mount(state['mount'], command.mount):
            return {'state': 'rejected', 'operation_id': command.operation_id,
                    'reason': 'mount_mismatch'}
        controller_id = state['controller_id']
        if controller_id is None:
            raise BusinessError('controller_not_bound', 400)

        original = journal.lookup_operation('flash', command.operation_id)
        if original is not None:
            if original['request'] != request:
                raise BusinessError('flash_parameters_conflict')
            return original['result']

        view = reconcile(journal, link, controller_id)
        original = journal.lookup_operation('flash', command.operation_id)
        if original is not None:
            if original['request'] != request:
                raise BusinessError('flash_parameters_conflict')
            return original['result']

        prepared = parse_prepared(view['record'])
        if view['record'].get('sealed'):
            raise BusinessError('paper_sealed')
        active = _is_active_station(station_id, view)
        if not active:
            # The replaced station may cash its own prepared-but-unflashed
            # cutpoint; anything else is a first emission it must not make.
            if not (prepared is not None and prepared['station_id'] == station_id
                    and prepared['operation_id'] == command.operation_id
                    and prepared['request'] == request):
                raise BusinessError('station_taken_over', 409,
                                    {'old_station_can_fulfill': prepared is not None,
                                     'prepared_operation_id':
                                     prepared['operation_id'] if prepared else None})

        if prepared is not None:
            if (prepared['operation_id'] != command.operation_id
                    or prepared['request'] != request):
                raise BusinessError('flash_prepared_pending', 202,
                                    {'prepared_operation_id': prepared['operation_id']})
            return _pulse_prepared(journal, link, station_id, command, view, prepared, request)

        return _prepare_and_pulse(journal, link, station_id, command, view, request)


def _validate_candidate(command, state, view):
    active = state['recipe']
    if command.recipe_id is not None and command.recipe_id != active['recipe_id']:
        return {'state': 'rejected', 'operation_id': command.operation_id, 'reason': 'stale_recipe'}
    mask = next((entry for entry in active['masks'] if entry['name'] == command.mask), None)
    if mask is None:
        return {'state': 'rejected', 'operation_id': command.operation_id,
                'reason': 'mask_not_approved'}
    candidate = apply_mask(view['dose'], mask['increment'])
    if not can_complete(active, candidate):
        return {'state': 'rejected', 'operation_id': command.operation_id,
                'reason': 'unreachable_remaining'}
    return None


def _prepare_and_pulse(journal, link, station_id, command, view, request):
    rejection = _validate_candidate(command, view['state'], view)
    if rejection is not None:
        journal.record_outcome('flash', command.operation_id, request, rejection)
        return rejection
    if view['record'].get('sealed'):
        raise BusinessError('paper_sealed')

    active = view['state']['recipe']
    mask = next(entry for entry in active['masks'] if entry['name'] == command.mask)
    prepared = {'operation_id': command.operation_id, 'mask': mask['name'],
                'increment': list(mask['increment']), 'recipe_id': active['recipe_id'],
                'station_id': station_id, 'request': request}
    def build_prepared(current):
        return {**current, 'prepared': prepared}

    def on_conflict(snapshot):
        record = parse_record(snapshot['record'])
        other = parse_prepared(record)
        if other is not None and other['request'] == request:
            return False
        if record.get('sealed'):
            raise BusinessError('paper_sealed')
        raise BusinessError('flash_prepared_pending', 202,
                            {'prepared_operation_id': other['operation_id'] if other else None})

    new_snapshot = _apply_with_retry(link, view['record']['controller_id'], view['snapshot'],
                                     build_prepared, on_conflict)
    refreshed = reconcile(journal, link, view['record']['controller_id'])
    prepared_now = parse_prepared(refreshed['record'])
    if prepared_now is None or prepared_now['request'] != request:
        raise BusinessError('flash_prepared_pending', 202,
                            {'prepared_operation_id':
                             prepared_now['operation_id'] if prepared_now else None})
    return _pulse_prepared(journal, link, station_id, command, refreshed, prepared_now, request)


def _pulse_prepared(journal, link, station_id, command, view, prepared, request):
    if prepared is None:
        raise BusinessError('flash_prepared_pending', 202)
    if prepared['request'] != request:
        raise BusinessError('flash_prepared_pending', 202,
                            {'prepared_operation_id': prepared['operation_id']})
    if view['record'].get('sealed'):
        raise BusinessError('paper_sealed')

    sequence = view['sequence'] + 1
    state = view['state']
    active = state['recipe']
    mask = next(entry for entry in active['masks'] if entry['name'] == command.mask)
    candidate = apply_mask(view['dose'], mask['increment'])
    if not can_complete(active, candidate):
        raise BusinessError('unreachable_remaining', 422)
    flash = {'operation_id': command.operation_id,
             'flash_id': f'flash:{command.mount.mount_id}:{sequence}',
             'mount': command.mount.as_payload(), 'sequence': sequence,
             'source': 'local' if command.recipe_id is None else 'remote',
             'mask': mask['name'], 'mask_batch_id': mask['batch_id'],
             'increment': list(mask['increment']), 'dose': list(candidate), 'recipe': active,
             'controller_id': state['controller_id'], 'station_id': station_id}
    pulse = {'station_id': station_id, 'increment': list(mask['increment']),
             'evidence': pulse_evidence(flash, request)}

    def build_cleared(current):
        return {**current, 'prepared': None}

    def on_conflict(snapshot):
        record = parse_record(snapshot['record'])
        if record.get('sealed'):
            raise BusinessError('paper_sealed')
        takeover = parse_takeover(record)
        if takeover is not None and takeover['station_id'] != station_id:
            # The replaced station is allowed to cash exactly its own prepared
            # cutpoint; the prepared entry must still belong to it.
            other_prepared = parse_prepared(record)
            if (other_prepared is None or other_prepared['request'] != request
                    or other_prepared['station_id'] != station_id):
                raise BusinessError('station_taken_over', 409,
                                    {'old_station_can_fulfill': other_prepared is not None,
                                     'prepared_operation_id':
                                     other_prepared['operation_id'] if other_prepared else None})
        other_prepared = parse_prepared(record)
        if other_prepared is not None and other_prepared['request'] == request:
            return True
        raise BusinessError('flash_prepared_pending', 202,
                            {'prepared_operation_id':
                             other_prepared['operation_id'] if other_prepared else None})

    new_snapshot = _apply_with_retry(link, state['controller_id'], view['snapshot'],
                                     build_cleared, on_conflict, pulse)
    if new_snapshot['sequence'] != sequence:
        raise BusinessError('controller_evidence_mismatch', 409)

    view = reconcile(journal, link, state['controller_id'])
    original = journal.lookup_operation('flash', command.operation_id)
    if original is None:
        raise BusinessError('controller_evidence_mismatch', 409)
    if original['request'] != request:
        raise BusinessError('flash_parameters_conflict')
    return original['result']


# ---------------------------------------------------------------------------
# Sealing and read views
# ---------------------------------------------------------------------------

def seal(journal, link, mount):
    with journal.unit_of_work():
        state = journal.get_mount_state(mount.paper_id)
        if state is None:
            raise BusinessError('lamp_paper_not_found', 404)
        if not matches_mount(state['mount'], mount):
            raise BusinessError('mount_mismatch')
        controller_id = state['controller_id']
        if controller_id is None:
            raise BusinessError('controller_not_bound', 400)
        try:
            view = reconcile(journal, link, controller_id)
        except Unavailable:
            raise BusinessError('seal_evidence_pending', 202)
        record = view['record']
        events = view['snapshot']['events']
        sequences = sorted(event['sequence'] for event in events)
        if sequences != list(range(1, len(sequences) + 1)):
            raise BusinessError('seal_evidence_pending', 202)
        if parse_prepared(record) is not None:
            raise BusinessError('seal_evidence_pending', 202)
        dose = view['dose']
        target = tuple(state['recipe']['target'])
        if dose != target:
            raise BusinessError('paper_not_at_target', 409)
        if record.get('sealed'):
            closed_sequence = record.get('closed_sequence')
            if closed_sequence != view['sequence']:
                raise BusinessError('controller_evidence_mismatch', 409)
        else:
            def build_sealed(current):
                return {**current, 'sealed': True, 'closed_sequence': view['sequence']}

            def on_conflict(snapshot):
                current = parse_record(snapshot['record'])
                if current.get('sealed'):
                    return False
                raise BusinessError('controller_revision_conflict')

            try:
                new_snapshot = _apply_with_retry(link, controller_id, view['snapshot'],
                                                 build_sealed, on_conflict)
            except Unavailable:
                raise BusinessError('seal_evidence_pending', 202)
            record = parse_record(new_snapshot['record'])
            if not record.get('sealed'):
                raise BusinessError('seal_evidence_pending', 202)

        takeover = parse_takeover(record)
        return {'state': 'sealed', 'mount': state['mount'].as_payload(),
                'recipe': state['recipe'], 'flashes': view['flashes'],
                'dose': list(view['dose']), 'sequence': view['sequence'],
                'controller_id': controller_id,
                'takeover_id': takeover['takeover_id'] if takeover else None,
                'closed_sequence': record['closed_sequence'],
                'active_station_id': takeover['station_id'] if takeover else None}


def trial_snapshot(journal, link, paper_id):
    with journal.unit_of_work():
        state = journal.get_mount_state(paper_id)
        if state is None:
            raise BusinessError('lamp_paper_not_found', 404)
        controller_id = state['controller_id']
        if controller_id is None:
            raise BusinessError('controller_not_bound', 400)
        view = reconcile(journal, link, controller_id)
        prepared = parse_prepared(view['record'])
        takeover = view['takeover']
        # After a takeover the old station may still cash the prepared cutpoint;
        # every other flash has to come from the replacement station.
        old_can_fulfill = takeover is None or (
            prepared is not None and prepared['station_id'] != takeover['station_id'])
        return {'mount': state['mount'].as_payload(), 'recipe': state['recipe'],
                'flashes': view['flashes'], 'dose': list(view['dose']),
                'sequence': view['sequence'], 'controller_id': controller_id,
                'active_station_id': takeover['station_id'] if takeover else None,
                'old_station_can_fulfill': old_can_fulfill,
                'sealed': bool(view['record'].get('sealed')),
                'closed_sequence': view['record'].get('closed_sequence'),
                'prepared_operation_id': prepared['operation_id'] if prepared else None}


def trial_flash_outcome(journal, link, mount, operation_id):
    with journal.unit_of_work():
        state = journal.get_mount_state(mount.paper_id)
        if state is None:
            raise BusinessError('lamp_paper_not_found', 404)
        if not matches_mount(state['mount'], mount):
            raise BusinessError('mount_mismatch')
        controller_id = state['controller_id']
        if controller_id is None:
            raise BusinessError('controller_not_bound', 400)
        local = journal.lookup_operation('flash', operation_id)
        if local is not None:
            return local['result']
        view = reconcile(journal, link, controller_id)
        for flash in view['flashes']:
            if flash['operation_id'] == operation_id:
                return {'state': 'flashed', **flash}
        prepared = parse_prepared(view['record'])
        if prepared is not None and prepared['operation_id'] == operation_id:
            raise BusinessError('flash_prepared_pending', 202,
                                {'prepared_operation_id': operation_id})
        raise BusinessError('operation_not_found', 404)
