import json

from contracts import dump, transaction
from paper.mount import MountIdentity


class LampJournal:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS lamp_mounts (
                paper_id TEXT PRIMARY KEY, mount TEXT NOT NULL,
                initial_recipe TEXT NOT NULL, active_recipe TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS lamp_operations (
                kind TEXT NOT NULL, operation_id TEXT NOT NULL,
                request TEXT NOT NULL, result TEXT NOT NULL,
                PRIMARY KEY (kind, operation_id)
            );
            CREATE TABLE IF NOT EXISTS lamp_flashes (
                paper_id TEXT NOT NULL REFERENCES lamp_mounts(paper_id),
                sequence INTEGER NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY (paper_id, sequence)
            );
            CREATE TABLE IF NOT EXISTS lamp_takeovers (
                paper_id TEXT PRIMARY KEY REFERENCES lamp_mounts(paper_id),
                body TEXT NOT NULL
            );
        ''')
        columns = {row['name'] for row in self.db.execute('PRAGMA table_info(lamp_mounts)')}
        if 'controller_id' not in columns:
            self.db.execute('ALTER TABLE lamp_mounts ADD COLUMN controller_id')

    def unit_of_work(self, *, writing=True):
        return transaction(self.db, writing=writing)

    def get_mount_state(self, paper_id):
        row = self.db.execute('SELECT * FROM lamp_mounts WHERE paper_id = ?',
                              (paper_id,)).fetchone()
        if row is None:
            return None
        keys = row.keys()
        state = {'mount': MountIdentity.from_payload(json.loads(row['mount'])),
                 'initial_recipe': json.loads(row['initial_recipe']),
                 'recipe': json.loads(row['active_recipe'])}
        state['controller_id'] = row['controller_id'] if 'controller_id' in keys else None
        return state

    def record_mount(self, mount, recipe, controller_id=None):
        self.db.execute(
            'INSERT INTO lamp_mounts (paper_id, mount, initial_recipe, active_recipe, controller_id)'
            ' VALUES (?, ?, ?, ?, ?)',
            (mount.paper_id, dump(mount.as_payload()), dump(recipe), dump(recipe), controller_id))

    def set_active_recipe(self, paper_id, recipe):
        self.db.execute('UPDATE lamp_mounts SET active_recipe = ? WHERE paper_id = ?',
                        (dump(recipe), paper_id))

    def lookup_operation(self, kind, operation_id):
        row = self.db.execute('''SELECT request, result FROM lamp_operations
            WHERE kind = ? AND operation_id = ?''', (kind, operation_id)).fetchone()
        if row is None:
            return None
        return {'request': json.loads(row['request']), 'result': json.loads(row['result'])}

    def record_outcome(self, kind, operation_id, request, result):
        self.db.execute('INSERT INTO lamp_operations VALUES (?, ?, ?, ?)',
                        (kind, operation_id, dump(request), dump(result)))

    def append_flash(self, paper_id, flash):
        self.db.execute('INSERT INTO lamp_flashes VALUES (?, ?, ?)',
                        (paper_id, flash['sequence'], dump(flash)))

    def list_flashes(self, paper_id):
        rows = self.db.execute('''SELECT body FROM lamp_flashes
            WHERE paper_id = ? ORDER BY sequence''', (paper_id,))
        return [json.loads(row['body']) for row in rows]

    def get_flash(self, paper_id, sequence):
        row = self.db.execute('''SELECT body FROM lamp_flashes
            WHERE paper_id = ? AND sequence = ?''', (paper_id, sequence)).fetchone()
        return None if row is None else json.loads(row['body'])

    def record_takeover(self, body):
        self.db.execute('INSERT INTO lamp_takeovers VALUES (?, ?)',
                        (body['mount']['paper_id'], dump(body)))

    def get_takeover(self, paper_id):
        row = self.db.execute('SELECT body FROM lamp_takeovers WHERE paper_id = ?',
                              (paper_id,)).fetchone()
        if row is None:
            return None
        return json.loads(row['body'])

    def get_takeover_by_id(self, takeover_id):
        row = self.db.execute('SELECT body FROM lamp_takeovers WHERE body LIKE ?',
                              (f'%"takeover_id":"{takeover_id}"%',)).fetchone()
        if row is None:
            return None
        body = json.loads(row['body'])
        return body if body['takeover_id'] == takeover_id else None
