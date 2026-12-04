from contracts import BusinessError, identifier, transaction
from finish.manifest import build_manifest
from finish.qualification import qualify_handoff
from paper.mount import MountIdentity, matches_mount


def _existing_handoff(archive, handoff_id, delivered):
    existing = archive.get_by_handoff(handoff_id)
    if existing is not None and existing['mount'] != delivered.as_payload():
        raise BusinessError('handoff_parameters_conflict')
    return existing


def develop_paper(register, store, amendments, archive, lamp, body):
    delivered = MountIdentity.from_payload(body.get('mount'))
    handoff_id = identifier(body.get('handoff_id'), 'handoff_id')
    paper_id = delivered.paper_id
    existing = _existing_handoff(archive, handoff_id, delivered)
    if existing is not None:
        return existing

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
