from dataclasses import dataclass

from finish.qualification import QualifiedPaper


@dataclass(frozen=True, slots=True)
class ArtifactManifest:
    artifact_id: str
    handoff_id: str
    paper: QualifiedPaper
    flashes: list[dict]
    receipt: dict

    def as_payload(self):
        return {'state': 'signed', 'artifact_id': self.artifact_id, 'handoff_id': self.handoff_id,
                'mount': self.paper.mount.as_payload(), 'recipe': self.paper.recipe,
                'dose': list(self.paper.dose), 'flashes': self.flashes, 'receipt': self.receipt}


def build_manifest(paper, snapshot, handoff_id):
    artifact_id = f'artifact:{handoff_id}'
    receipt = {'receipt_id': f'develop-receipt:{handoff_id}', 'artifact_id': artifact_id,
               'handoff_id': handoff_id, 'mount': paper.mount.as_payload(),
               'recipe_id': paper.recipe['recipe_id'], 'dose': list(paper.dose),
               'last_flash_sequence': snapshot.sequence}
    return ArtifactManifest(artifact_id, handoff_id, paper, snapshot.flashes, receipt)
