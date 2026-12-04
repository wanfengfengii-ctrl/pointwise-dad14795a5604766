from calibration.targets import exact_fill


def apply_mask(dose, increment):
    left, right = dose
    dl, dr = increment
    return (left + dl, right + dr)


def sum_dose(flashes):
    dose = (0, 0)
    for flash in flashes:
        dose = apply_mask(dose, flash['increment'])
    return dose


def can_complete(recipe, dose):
    left, right = recipe['target']
    current_left, current_right = dose
    remaining = (left - current_left, right - current_right)
    return exact_fill(remaining, (mask['increment'] for mask in recipe['masks']))
