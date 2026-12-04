import json

from contracts import BusinessError, dump
from finish.manifest import ArtifactManifest


class ArtifactArchive:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS artifacts (
            artifact_id TEXT PRIMARY KEY, handoff_id TEXT NOT NULL UNIQUE,
            paper_id TEXT NOT NULL UNIQUE REFERENCES papers(paper_id), body TEXT NOT NULL
        )''')

    def save_signed(self, manifest: ArtifactManifest):
        document = manifest.as_payload()
        self.db.execute('INSERT INTO artifacts VALUES (?, ?, ?, ?)',
                        (manifest.artifact_id, manifest.handoff_id,
                         manifest.paper.mount.paper_id, dump(document)))
        return document

    def get_by_handoff(self, handoff_id):
        row = self.db.execute('SELECT body FROM artifacts WHERE handoff_id = ?',
                              (handoff_id,)).fetchone()
        return None if row is None else json.loads(row['body'])

    def get_artifact(self, artifact_id):
        row = self.db.execute('SELECT body FROM artifacts WHERE artifact_id = ?',
                              (artifact_id,)).fetchone()
        if row is None:
            raise BusinessError('artifact_not_found', 404)
        return json.loads(row['body'])
