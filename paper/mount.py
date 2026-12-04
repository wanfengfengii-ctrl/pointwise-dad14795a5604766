from dataclasses import dataclass

from contracts import BusinessError, identifier, object_value


@dataclass(frozen=True, slots=True)
class MountIdentity:
    paper_id: str
    mount_id: str
    face: str

    @classmethod
    def from_payload(cls, body):
        body = object_value(body, 'mount')
        paper_id = identifier(body.get('paper_id'), 'paper_id')
        mount_id = identifier(body.get('mount_id'), 'mount_id')
        face = body.get('face')
        if face not in ('front', 'back'):
            raise BusinessError('invalid_face', 400)
        return cls(paper_id, mount_id, face)

    def as_payload(self):
        return {'paper_id': self.paper_id, 'mount_id': self.mount_id, 'face': self.face}


def bind_mount(paper_id, face):
    paper_id = identifier(paper_id, 'paper_id')
    return MountIdentity.from_payload({'paper_id': paper_id, 'mount_id': f'mount:{paper_id}',
                                       'face': face})


def matches_mount(left, right):
    return left == right
