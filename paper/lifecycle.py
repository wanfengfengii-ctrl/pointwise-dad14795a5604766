from enum import StrEnum

from contracts import BusinessError
from paper.mount import matches_mount


class PaperState(StrEnum):
    PENDING = 'mount_pending'
    MOUNTED = 'mounted'
    HANDED_OFF = 'handed_off'


def confirm_mount_state(state, reserved_mount, reported_mount):
    if not matches_mount(reserved_mount, reported_mount):
        raise BusinessError('mount_mismatch')
    if state not in (PaperState.PENDING, PaperState.MOUNTED):
        raise BusinessError('paper_not_pending_mount')
    return PaperState.MOUNTED


def accept_handoff_state(state, current_mount, delivered_mount):
    if not matches_mount(current_mount, delivered_mount):
        raise BusinessError('mount_mismatch')
    if state != PaperState.MOUNTED:
        raise BusinessError('paper_not_mounted')
    return PaperState.HANDED_OFF
