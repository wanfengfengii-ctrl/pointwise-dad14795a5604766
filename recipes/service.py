import argparse
from contextlib import closing

from calibration.catalog import ProofCatalog
from contracts import BusinessError, connect, identifier
from finish.archive import ArtifactArchive
from finish.intake import develop_paper
from lamp.service import json_server, request_json
from lamp.view import LampSnapshot
from paper.issue import issue_paper
from paper.register import PaperRegister
from recipes.amend import AmendRequest, AmendService
from recipes.freeze import freeze_recipe
from recipes.status import get_status
from recipes.store import RecipeStore


class LampClient:
    def __init__(self, origin):
        self.origin = origin

    def confirm_mount(self, mount, recipe):
        return request_json(self.origin, '/mount', {'mount': mount.as_payload(), 'recipe': recipe})

    def submit_amendment(self, request):
        return request_json(self.origin, '/activate', request)

    def lookup_outcome(self, kind, operation_id):
        response = request_json(self.origin, '/outcome', {'kind': kind, 'operation_id': operation_id})
        return response['outcome']

    def read_snapshot(self, paper_id):
        response = request_json(self.origin, '/snapshot', {'paper_id': paper_id})
        return LampSnapshot.from_payload(response)


class DeskApplication:
    def __init__(self, database, lamp):
        self.database = database
        self.lamp = lamp
        with closing(connect(database)) as db:
            ProofCatalog(db).initialize()
            RecipeStore(db).initialize()
            PaperRegister(db).initialize()
            ArtifactArchive(db).initialize()

    def handle_json(self, path, body):
        with closing(connect(self.database)) as db:
            if path == '/proof':
                return ProofCatalog(db).submit(body)
            store = RecipeStore(db)
            if path == '/freeze':
                return freeze_recipe(ProofCatalog(db), store, body.get('batch_id'))
            if path == '/artifact':
                artifact_id = identifier(body.get('artifact_id'), 'artifact_id')
                return ArtifactArchive(db).get_artifact(artifact_id)

            register = PaperRegister(db)
            if path == '/issue':
                return issue_paper(register, store, self.lamp, body)
            amendments = AmendService(store, register, self.lamp)
            if path == '/amend':
                return amendments.submit(AmendRequest.from_payload(body))
            if path == '/status':
                paper_id = identifier(body.get('paper_id'), 'paper_id')
                operation_id = body.get('operation_id')
                if operation_id is not None:
                    operation_id = identifier(operation_id, 'operation_id')
                return get_status(store, register, amendments, self.lamp, paper_id, operation_id)
            if path == '/develop':
                return develop_paper(register, store, amendments, ArtifactArchive(db), self.lamp, body)
        raise BusinessError('route_not_found', 404)


def serve_desk(database, lamp_origin, port):
    application = DeskApplication(database, LampClient(lamp_origin))
    return json_server(('127.0.0.1', port), application.handle_json)


def main():
    parser = argparse.ArgumentParser(description='Run the workshop recipe desk')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--lamp', default='http://127.0.0.1:8766')
    args = parser.parse_args()
    with serve_desk(args.db, args.lamp, args.port) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
