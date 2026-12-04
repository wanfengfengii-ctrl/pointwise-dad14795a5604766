from dataclasses import dataclass

from contracts import BusinessError, dose_pair, identifier, object_value


@dataclass(frozen=True, slots=True)
class Mask:
    batch_id: str
    name: str
    increment: tuple[int, int]

    def as_payload(self):
        return {'batch_id': self.batch_id, 'name': self.name,
                'increment': list(self.increment)}


def validate_masks(batch_id, values):
    if not isinstance(values, list) or not values:
        raise BusinessError('missing_masks', 400)
    masks = {}
    for value in values:
        value = object_value(value, 'mask')
        name = identifier(value.get('name'), 'mask_name')
        increment = dose_pair(value.get('increment'), 'increment')
        if name in masks:
            raise BusinessError('duplicate_mask', 400)
        if increment == (0, 0):
            raise BusinessError('empty_mask', 400)
        if value.get('batch_id', batch_id) != batch_id:
            raise BusinessError('mask_batch_mismatch', 400)
        masks[name] = Mask(batch_id, name, increment)
    return tuple(masks.values())
