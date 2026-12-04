from dataclasses import dataclass

from contracts import BusinessError
from paper.mount import MountIdentity, matches_mount


@dataclass(frozen=True, slots=True)
class QualifiedPaper:
    mount: MountIdentity
    recipe: dict
    dose: tuple[int, int]


def qualify_handoff(delivered, mounted, recipe, snapshot):
    if not matches_mount(delivered, mounted) or not matches_mount(mounted, snapshot.mount):
        raise BusinessError('mount_mismatch')
    if snapshot.recipe != recipe:
        raise BusinessError('unverified_recipe')
    if tuple(recipe['target']) != snapshot.dose:
        raise BusinessError('paper_not_at_target')
    return QualifiedPaper(mounted, recipe, snapshot.dose)
