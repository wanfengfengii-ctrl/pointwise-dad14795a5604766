from dataclasses import dataclass

from calibration.masks import Mask, validate_masks
from contracts import BusinessError, dose_pair, identifier, object_value, transaction


@dataclass(frozen=True, slots=True)
class FrozenRecipe:
    recipe_id: str
    batch_id: str
    target: tuple[int, int]
    masks: tuple[Mask, ...]

    @classmethod
    def from_payload(cls, body):
        body = object_value(body, 'recipe')
        batch_id = identifier(body.get('batch_id'), 'batch_id')
        recipe_id = identifier(body.get('recipe_id'), 'recipe_id')
        if recipe_id != f'frozen:{batch_id}' or body.get('previous_recipe_id') is not None:
            raise BusinessError('invalid_initial_recipe', 400)
        return cls(recipe_id, batch_id, dose_pair(body.get('target'), 'target'),
                   validate_masks(batch_id, body.get('masks')))

    def as_payload(self):
        return {'recipe_id': self.recipe_id, 'batch_id': self.batch_id,
                'target': list(self.target), 'previous_recipe_id': None,
                'masks': [mask.as_payload() for mask in self.masks]}


def freeze_recipe(catalog, store, batch_id):
    batch_id = identifier(batch_id, 'batch_id')
    with transaction(store.db):
        proof = catalog.get_qualified(batch_id)
        recipe = FrozenRecipe(f'frozen:{batch_id}', batch_id, tuple(proof['target']),
                              validate_masks(batch_id, proof['masks']))
        return store.save_frozen(recipe.as_payload())


def revision_payload(base, operation_id, target):
    return {**base, 'recipe_id': f'amend:{operation_id}',
            'previous_recipe_id': base['recipe_id'], 'target': list(target)}
