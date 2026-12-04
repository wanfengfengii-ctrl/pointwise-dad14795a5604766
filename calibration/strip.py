from dataclasses import dataclass

from contracts import BusinessError, object_value


@dataclass(frozen=True, slots=True)
class StripReading:
    zero: int
    left: int
    right: int

    @property
    def target(self):
        return (self.left - self.zero, self.right - self.zero)

    def as_payload(self):
        return {'zero': self.zero, 'left': self.left, 'right': self.right}


def read_strip(zero, readings):
    readings = object_value(readings, 'readings')
    left, right = readings.get('left'), readings.get('right')
    if left is None or right is None:
        raise BusinessError('missing_reading', 400)
    if any(type(value) is not int for value in (zero, left, right)):
        raise BusinessError('invalid_reading', 400)
    reading = StripReading(zero, left, right)
    if min(reading.target) < 0:
        raise BusinessError('negative_grid_difference', 400)
    return reading
