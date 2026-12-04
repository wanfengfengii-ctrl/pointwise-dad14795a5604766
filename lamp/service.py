import argparse
from contextlib import closing

from contracts import BusinessError, connect, identifier
from lamp.activation import accept_amendment, confirm_initial_recipe
from lamp.exposure import FlashCommand, accept_flash
from lamp.http import json_server
from lamp.journal import LampJournal
from lamp.trial import ControllerLink
from lamp import trial_service
from lamp.view import lookup_outcome, read_snapshot
from paper.mount import MountIdentity
from recipes.freeze import FrozenRecipe


class LampApplication:
    def __init__(self, database, station_id='main', controller_origin=None):
        self.database = database
        self.station_id = station_id
        self.controller = ControllerLink(controller_origin) if controller_origin else None
        with closing(connect(database)) as db:
            LampJournal(db).initialize()

    def _require_controller(self):
        if self.controller is None:
            raise BusinessError('controller_not_configured', 503)
        return self.controller

    def local_flash(self, journal, body):
        command = FlashCommand.from_payload(body, local=True)
        state = journal.get_mount_state(command.mount.paper_id)
        if state is not None and state['controller_id'] is not None:
            return trial_service.trial_flash(journal, self._require_controller(),
                                             self.station_id, command)
        return accept_flash(journal, command)

    def flash(self, journal, body):
        command = FlashCommand.from_payload(body)
        state = journal.get_mount_state(command.mount.paper_id)
        if state is not None and state['controller_id'] is not None:
            return trial_service.trial_flash(journal, self._require_controller(),
                                             self.station_id, command)
        return accept_flash(journal, command)

    def mount(self, journal, body):
        mount = MountIdentity.from_payload(body.get('mount'))
        recipe = FrozenRecipe.from_payload(body.get('recipe')).as_payload()
        controller_id = body.get('controller_id')
        if controller_id is None:
            return confirm_initial_recipe(journal, mount, recipe)
        controller_id = identifier(controller_id, 'controller_id')
        return trial_service.confirm_trial_mount(journal, self._require_controller(),
                                                 mount, recipe, controller_id)

    def handle_json(self, path, body):
        if path == '/local-flash':
            with closing(connect(self.database)) as db:
                return self.local_flash(LampJournal(db), body)
        with closing(connect(self.database)) as db:
            journal = LampJournal(db)
            if path == '/mount':
                return self.mount(journal, body)
            if path == '/flash':
                return self.flash(journal, body)
            if path == '/activate':
                mount = MountIdentity.from_payload(body.get('mount'))
                state = journal.get_mount_state(mount.paper_id)
                if state is not None and state['controller_id'] is not None:
                    raise BusinessError('trial_amendment_not_allowed')
                return accept_amendment(journal, body)
            if path == '/takeover':
                return trial_service.takeover(journal, self._require_controller(),
                                              self.station_id, body)
            if path == '/seal':
                mount = MountIdentity.from_payload(body.get('mount'))
                return trial_service.seal(journal, self._require_controller(), mount)
            if path == '/snapshot':
                paper_id = identifier(body.get('paper_id'), 'paper_id')
                state = journal.get_mount_state(paper_id)
                if state is not None and state['controller_id'] is not None:
                    return trial_service.trial_snapshot(journal, self._require_controller(), paper_id)
                return read_snapshot(journal, paper_id).as_payload()
            if path == '/outcome':
                return self.outcome(journal, body)
        raise BusinessError('route_not_found', 404)

    def outcome(self, journal, body):
        kind = body.get('kind')
        operation_id = identifier(body.get('operation_id'), 'operation_id')
        if kind == 'takeover':
            mount_body = body.get('mount')
            if mount_body is not None:
                mount = MountIdentity.from_payload(mount_body)
                payload = journal.get_takeover(mount.paper_id)
                if payload is not None and payload['takeover_id'] == operation_id:
                    return {'outcome': payload}
            payload = journal.get_takeover_by_id(operation_id)
            if payload is None:
                raise BusinessError('operation_not_found', 404)
            return {'outcome': payload}
        if kind == 'flash' and body.get('mount') is not None:
            mount = MountIdentity.from_payload(body.get('mount'))
            state = journal.get_mount_state(mount.paper_id)
            if state is not None and state['controller_id'] is not None:
                return {'outcome': trial_service.trial_flash_outcome(
                    journal, self._require_controller(), mount, operation_id)}
        return {'outcome': lookup_outcome(journal, kind, operation_id)}


def serve_lamp(database, port, station_id='main', controller_origin=None):
    application = LampApplication(database, station_id, controller_origin)
    return json_server(('127.0.0.1', port), application.handle_json)


def main():
    parser = argparse.ArgumentParser(description='Run the workshop lamp service')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--station-id', default='main')
    parser.add_argument('--controller')
    args = parser.parse_args()
    with serve_lamp(args.db, args.port, args.station_id, args.controller) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
