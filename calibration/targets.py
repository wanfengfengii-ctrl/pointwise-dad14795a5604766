from collections import deque
from dataclasses import dataclass

from calibration.masks import Mask
from calibration.strip import StripReading
from contracts import BusinessError


@dataclass(frozen=True, slots=True)
class ProofTarget:
    batch_id: str
    reading: StripReading
    masks: tuple[Mask, ...]

    def as_payload(self):
        return {'state': 'qualified', 'batch_id': self.batch_id,
                'reading': self.reading.as_payload(),
                'target': list(self.reading.target),
                'masks': [mask.as_payload() for mask in self.masks]}


def exact_fill(remaining, increments):
    remaining = tuple(remaining)
    if min(remaining) < 0:
        return False
    increments = tuple(increments)
    origin = (0, 0)
    reached = {origin}
    frontier = deque([origin])
    while frontier:
        left, right = frontier.popleft()
        if (left, right) == remaining:
            return True
        for dl, dr in increments:
            candidate = (left + dl, right + dr)
            if (candidate[0] <= remaining[0] and candidate[1] <= remaining[1]
                    and candidate not in reached):
                reached.add(candidate)
                frontier.append(candidate)
    return False


def qualify_target(batch_id, reading, masks):
    if not exact_fill(reading.target, (mask.increment for mask in masks)):
        raise BusinessError('unreachable_target', 422)
    return ProofTarget(batch_id, reading, masks)
