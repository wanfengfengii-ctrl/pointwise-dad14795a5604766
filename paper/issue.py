from contracts import Unavailable, identifier, transaction
from paper.lifecycle import PaperState
from paper.mount import bind_mount


def issue_paper(register, store, lamp, body):
    mount = bind_mount(body.get('paper_id'), body.get('face'))
    recipe_id = identifier(body.get('recipe_id'), 'recipe_id')
    load_ref = identifier(body.get('load_ref'), 'load_ref')
    with transaction(store.db):
        recipe = store.get_frozen(recipe_id)
        if register.reserve_issue(mount, recipe_id, load_ref):
            store.bind_initial_recipe(mount.paper_id, recipe)

    pending = {'state': PaperState.PENDING, 'mount': mount.as_payload(),
               'recipe': recipe, 'load_ref': load_ref}
    try:
        confirmation = lamp.confirm_mount(mount, recipe)
    except Unavailable:
        return pending
    if (confirmation.get('mount') != mount.as_payload()
            or confirmation.get('state') != 'confirmed'
            or confirmation.get('recipe') != recipe or confirmation.get('dose') != [0, 0]):
        return pending

    with transaction(store.db):
        state = register.confirm_mount(mount)
    return {**pending, 'state': state}
