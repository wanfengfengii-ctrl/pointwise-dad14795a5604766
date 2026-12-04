from contracts import Unavailable, identifier, transaction
from paper.lifecycle import PaperState
from paper.mount import bind_mount


def issue_paper(register, store, lamp, body):
    mount = bind_mount(body.get('paper_id'), body.get('face'))
    recipe_id = identifier(body.get('recipe_id'), 'recipe_id')
    load_ref = identifier(body.get('load_ref'), 'load_ref')
    controller_id = body.get('controller_id')
    if controller_id is not None:
        controller_id = identifier(controller_id, 'controller_id')
    with transaction(store.db):
        recipe = store.get_frozen(recipe_id)
        if register.reserve_issue(mount, recipe_id, load_ref, controller_id):
            store.bind_initial_recipe(mount.paper_id, recipe)

    pending = {'state': PaperState.PENDING, 'mount': mount.as_payload(),
               'recipe': recipe, 'load_ref': load_ref}
    if controller_id is not None:
        pending['controller_id'] = controller_id
    try:
        confirmation = lamp.confirm_mount(mount, recipe, controller_id)
    except Unavailable:
        return pending
    if (confirmation.get('mount') != mount.as_payload()
            or confirmation.get('state') != 'confirmed'
            or confirmation.get('recipe') != recipe or confirmation.get('dose') != [0, 0]):
        return pending
    if controller_id is not None and confirmation.get('controller_id') != controller_id:
        return pending

    with transaction(store.db):
        state = register.confirm_mount(mount)
    return {**pending, 'state': state}
