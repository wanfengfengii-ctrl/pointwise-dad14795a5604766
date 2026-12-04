import json

from contracts import BusinessError, dump
from paper.lifecycle import PaperState, accept_handoff_state, confirm_mount_state
from paper.mount import MountIdentity, matches_mount


class PaperRegister:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS papers (
            paper_id TEXT PRIMARY KEY, mount TEXT NOT NULL,
            initial_recipe_id TEXT NOT NULL, load_ref TEXT NOT NULL,
            state TEXT NOT NULL, handoff_id TEXT, artifact_id TEXT
        )''')
        columns = {row['name'] for row in self.db.execute('PRAGMA table_info(papers)')}
        if 'controller_id' not in columns:
            self.db.execute('ALTER TABLE papers ADD COLUMN controller_id')

    def get_paper(self, paper_id):
        row = self.db.execute('SELECT * FROM papers WHERE paper_id = ?', (paper_id,)).fetchone()
        if row is None:
            raise BusinessError('paper_not_found', 404)
        keys = row.keys()
        paper = {**dict(row), 'mount': MountIdentity.from_payload(json.loads(row['mount']))}
        paper['controller_id'] = row['controller_id'] if 'controller_id' in keys else None
        return paper

    def reserve_issue(self, mount, recipe_id, load_ref, controller_id=None):
        exists = self.db.execute('SELECT 1 FROM papers WHERE paper_id = ?',
                                 (mount.paper_id,)).fetchone()
        if exists:
            paper = self.get_paper(mount.paper_id)
            if paper['state'] != PaperState.PENDING:
                raise BusinessError('paper_already_issued')
            if (not matches_mount(paper['mount'], mount) or paper['initial_recipe_id'] != recipe_id
                    or paper['load_ref'] != load_ref
                    or paper['controller_id'] != controller_id):
                raise BusinessError('issue_parameters_conflict')
            return False
        self.db.execute(
            'INSERT INTO papers (paper_id, mount, initial_recipe_id, load_ref, state,'
            ' handoff_id, artifact_id, controller_id) VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)',
            (mount.paper_id, dump(mount.as_payload()), recipe_id, load_ref,
             PaperState.PENDING, controller_id))
        return True

    def confirm_mount(self, reported):
        paper = self.get_paper(reported.paper_id)
        next_state = confirm_mount_state(paper['state'], paper['mount'], reported)
        self.db.execute('UPDATE papers SET state = ? WHERE paper_id = ?',
                        (next_state, reported.paper_id))
        return next_state

    def get_mounted(self, paper_id):
        paper = self.get_paper(paper_id)
        if paper['state'] != PaperState.MOUNTED:
            raise BusinessError('paper_not_mounted')
        return paper

    def record_handoff(self, mount, handoff_id, artifact_id):
        paper = self.get_paper(mount.paper_id)
        next_state = accept_handoff_state(paper['state'], paper['mount'], mount)
        self.db.execute('''UPDATE papers SET state = ?, handoff_id = ?, artifact_id = ?
            WHERE paper_id = ?''', (next_state, handoff_id, artifact_id, mount.paper_id))
