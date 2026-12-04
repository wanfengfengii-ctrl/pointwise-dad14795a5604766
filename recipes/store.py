import json

from contracts import BusinessError, dump


class RecipeStore:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS frozen_recipes (
                recipe_id TEXT PRIMARY KEY, body TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS current_recipes (
                paper_id TEXT PRIMARY KEY, body TEXT NOT NULL,
                verified_sequence INTEGER NOT NULL, verified_dose TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS amendments (
                operation_id TEXT PRIMARY KEY, paper_id TEXT NOT NULL,
                request TEXT NOT NULL, result TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_pending_amendment
                ON amendments(paper_id) WHERE result IS NULL;
        ''')

    def get_frozen(self, recipe_id):
        row = self.db.execute('SELECT body FROM frozen_recipes WHERE recipe_id = ?',
                              (recipe_id,)).fetchone()
        if row is None:
            raise BusinessError('frozen_recipe_not_found', 404)
        return json.loads(row['body'])

    def save_frozen(self, recipe):
        self.db.execute('INSERT INTO frozen_recipes VALUES (?, ?) ON CONFLICT DO NOTHING',
                        (recipe['recipe_id'], dump(recipe)))
        return self.get_frozen(recipe['recipe_id'])

    def bind_initial_recipe(self, paper_id, recipe):
        self.db.execute('INSERT INTO current_recipes VALUES (?, ?, 0, ?)',
                        (paper_id, dump(recipe), dump([0, 0])))

    def get_current_recipe(self, paper_id):
        row = self.db.execute('SELECT body FROM current_recipes WHERE paper_id = ?',
                              (paper_id,)).fetchone()
        if row is None:
            raise BusinessError('paper_recipe_not_found', 404)
        return json.loads(row['body'])

    def record_pending(self, request):
        self.db.execute('INSERT INTO amendments VALUES (?, ?, ?, NULL)',
                        (request['operation_id'], request['mount']['paper_id'], dump(request)))
        return {'request': request, 'result': None}

    @staticmethod
    def _amendment(row):
        if row is None:
            return None
        return {'request': json.loads(row['request']),
                'result': json.loads(row['result']) if row['result'] is not None else None}

    def get_amendment(self, operation_id):
        row = self.db.execute('SELECT request, result FROM amendments WHERE operation_id = ?',
                              (operation_id,)).fetchone()
        return self._amendment(row)

    def get_pending(self, paper_id):
        row = self.db.execute('''SELECT request, result FROM amendments
            WHERE paper_id = ? AND result IS NULL''', (paper_id,)).fetchone()
        return self._amendment(row)

    def get_latest(self, paper_id):
        row = self.db.execute('''SELECT request, result FROM amendments
            WHERE paper_id = ? ORDER BY rowid DESC LIMIT 1''', (paper_id,)).fetchone()
        return self._amendment(row)

    def settle_amendment(self, request, result):
        paper_id = request['mount']['paper_id']
        cursor = self.db.execute('''UPDATE amendments SET result = ?
            WHERE operation_id = ? AND result IS NULL''',
            (dump(result), request['operation_id']))
        if cursor.rowcount != 1:
            raise RuntimeError('amendment must be pending in the settlement transaction')
        outcome = result['outcome']
        if result['state'] == 'accepted':
            self.db.execute('UPDATE current_recipes SET body = ? WHERE paper_id = ?',
                            (dump(outcome['recipe']), paper_id))
        self.record_verified_dose(paper_id, outcome['at_sequence'], outcome['dose'])
        return result

    def record_verified_dose(self, paper_id, sequence, dose):
        self.db.execute('''UPDATE current_recipes SET verified_sequence = ?, verified_dose = ?
            WHERE paper_id = ? AND verified_sequence < ?''',
            (sequence, dump(list(dose)), paper_id, sequence))

    def get_verified_progress(self, paper_id):
        row = self.db.execute('''SELECT verified_sequence, verified_dose
            FROM current_recipes WHERE paper_id = ?''', (paper_id,)).fetchone()
        return row['verified_sequence'], json.loads(row['verified_dose'])
