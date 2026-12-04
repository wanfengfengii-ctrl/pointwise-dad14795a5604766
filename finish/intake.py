from contracts import BusinessError, Unavailable, identifier, transaction
from finish.manifest import build_manifest, build_trial_manifest
from finish.qualification import qualify_handoff
from paper.mount import MountIdentity, matches_mount


def _existing_handoff(archive, handoff_id, delivered):
    existing = archive.get_by_handoff(handoff_id)
    if existing is not None and existing['mount'] != delivered.as_payload():
        raise BusinessError('handoff_parameters_conflict')
    return existing


def _develop_trial(register, store, archive, lamp, paper, delivered, handoff_id):
    try:
        sealed = lamp.seal(delivered)
    except Unavailable:
        raise BusinessError('develop_evidence_pending', 202)
    except BusinessError as error:
        if error.status == 202:
            raise BusinessError('develop_evidence_pending', 202)
        raise

    with transaction(store.db, writing=False):
        recipe = store.get_current_recipe(delivered.paper_id)
    if sealed['recipe'] != recipe:
        raise BusinessError('unverified_recipe', 409)
    if tuple(recipe['target']) != tuple(sealed['dose']):
        raise BusinessError('paper_not_at_target', 409)
    sequences = [flash['sequence'] for flash in sealed['flashes']]
    if sequences != list(range(1, sealed['closed_sequence'] + 1)):
        raise BusinessError('develop_evidence_pending', 202)

    with transaction(store.db):
        existing = _existing_handoff(archive, handoff_id, delivered)
        if existing is not None:
            return existing
        current = register.get_mounted(delivered.paper_id)
        if store.get_pending(delivered.paper_id) is not None:
            raise BusinessError('amendment_pending')
        if store.get_current_recipe(delivered.paper_id) != recipe:
            raise BusinessError('unverified_recipe')
        manifest = build_trial_manifest(current['mount'], recipe, sealed, handoff_id)
        register.record_handoff(delivered, handoff_id, manifest.artifact_id)
        store.record_verified_dose(delivered.paper_id, sealed['sequence'], sealed['dose'])
        return archive.save_signed(manifest)


def develop_paper(register, store, amendments, archive, lamp, body):
    delivered = MountIdentity.from_payload(body.get('mount'))
    handoff_id = identifier(body.get('handoff_id'), 'handoff_id')
    paper_id = delivered.paper_id
    existing = _existing_handoff(archive, handoff_id, delivered)
    if existing is not None:
        return existing

    with transaction(store.db, writing=False):
        paper = register.get_mounted(paper_id)
        if not matches_mount(paper['mount'], delivered):
            raise BusinessError('mount_mismatch')
        trial = paper['controller_id'] is not None

    if trial:
        return _develop_trial(register, store, archive, lamp, paper, delivered, handoff_id)

    amendments.reconcile_pending(paper_id)
    with transaction(store.db, writing=False):
        existing = _existing_handoff(archive, handoff_id, delivered)
        if existing is not None:
            return existing
        paper = register.get_mounted(paper_id)
        if not matches_mount(paper['mount'], delivered):
            raise BusinessError('mount_mismatch')
        if store.get_pending(paper_id) is not None:
            raise BusinessError('amendment_pending')
        recipe = store.get_current_recipe(paper_id)

    snapshot = lamp.read_snapshot(paper_id)
    qualified = qualify_handoff(delivered, paper['mount'], recipe, snapshot)
    manifest = build_manifest(qualified, snapshot, handoff_id)
    with transaction(store.db):
        existing = _existing_handoff(archive, handoff_id, delivered)
        if existing is not None:
            return existing
        paper = register.get_mounted(paper_id)
        if store.get_pending(paper_id) is not None:
            raise BusinessError('amendment_pending')
        if store.get_current_recipe(paper_id) != recipe:
            raise BusinessError('unverified_recipe')
        # A paper already at this target cannot admit another first flash under it.
        register.record_handoff(delivered, handoff_id, manifest.artifact_id)
        store.record_verified_dose(paper_id, snapshot.sequence, snapshot.dose)
        return archive.save_signed(manifest)
