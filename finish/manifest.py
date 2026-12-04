from dataclasses import dataclass

from contracts import BusinessError
from finish.qualification import QualifiedPaper


@dataclass(frozen=True, slots=True)
class ArtifactManifest:
    artifact_id: str
    handoff_id: str
    paper: QualifiedPaper
    flashes: list[dict]
    receipt: dict
    trial: dict | None = None

    def as_payload(self):
        document = {'state': 'signed', 'artifact_id': self.artifact_id,
                    'handoff_id': self.handoff_id,
                    'mount': self.paper.mount.as_payload(), 'recipe': self.paper.recipe,
                    'dose': list(self.paper.dose), 'flashes': self.flashes,
                    'receipt': self.receipt}
        if self.trial is not None:
            document.update(self.trial)
        return document


def build_manifest(paper, snapshot, handoff_id):
    artifact_id = f'artifact:{handoff_id}'
    receipt = {'receipt_id': f'develop-receipt:{handoff_id}', 'artifact_id': artifact_id,
               'handoff_id': handoff_id, 'mount': paper.mount.as_payload(),
               'recipe_id': paper.recipe['recipe_id'], 'dose': list(paper.dose),
               'last_flash_sequence': snapshot.sequence}
    return ArtifactManifest(artifact_id, handoff_id, paper, snapshot.flashes, receipt)


def build_trial_manifest(mounted, recipe, sealed, handoff_id):
    if mounted.as_payload() != sealed['mount']:
        raise BusinessError('mount_mismatch')
    artifact_id = f'artifact:{handoff_id}'
    receipt = {'receipt_id': f'develop-receipt:{handoff_id}', 'artifact_id': artifact_id,
               'handoff_id': handoff_id, 'mount': sealed['mount'],
               'recipe_id': recipe['recipe_id'], 'dose': list(sealed['dose']),
               'last_flash_sequence': sealed['closed_sequence'],
               'controller_id': sealed['controller_id']}
    qualified = QualifiedPaper(mounted, recipe, tuple(sealed['dose']))
    trial = {'controller_id': sealed['controller_id'], 'takeover_id': sealed['takeover_id'],
             'closed_sequence': sealed['closed_sequence']}
    return ArtifactManifest(artifact_id, handoff_id, qualified, sealed['flashes'], receipt, trial)
