import json

from calibration.masks import validate_masks
from calibration.strip import read_strip
from calibration.targets import qualify_target
from contracts import BusinessError, dump, identifier, transaction


class ProofCatalog:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS proof_batches (
            batch_id TEXT PRIMARY KEY, submission TEXT NOT NULL,
            result TEXT NOT NULL, qualified INTEGER NOT NULL
        )''')

    def submit(self, body):
        batch_id = identifier(body.get('batch_id'), 'batch_id')
        submission = {field: body.get(field) for field in ('zero', 'readings', 'masks')}
        encoded = dump(submission)
        with transaction(self.db):
            old = self.db.execute('SELECT * FROM proof_batches WHERE batch_id = ?',
                                  (batch_id,)).fetchone()
            if old and old['qualified']:
                if old['submission'] != encoded:
                    raise BusinessError('qualified_batch_immutable')
                return json.loads(old['result'])

            failure = None
            try:
                reading = read_strip(submission['zero'], submission['readings'])
                masks = validate_masks(batch_id, submission['masks'])
                result = qualify_target(batch_id, reading, masks).as_payload()
            except BusinessError as error:
                failure = error
                result = {'state': 'rejected', 'batch_id': batch_id, 'error': error.code}
            self.db.execute('''INSERT INTO proof_batches VALUES (?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET submission = excluded.submission,
                    result = excluded.result, qualified = excluded.qualified''',
                (batch_id, encoded, dump(result), int(failure is None)))
        if failure is not None:
            raise failure
        return result

    def get_qualified(self, batch_id):
        row = self.db.execute('''SELECT result FROM proof_batches
            WHERE batch_id = ? AND qualified = 1''', (batch_id,)).fetchone()
        if row is None:
            raise BusinessError('qualified_proof_not_found', 404)
        return json.loads(row['result'])
