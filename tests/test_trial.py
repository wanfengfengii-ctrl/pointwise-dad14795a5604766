from contracts import BusinessError
from db_copy import copy_database
from lamp.http import request_json
from lamp.service import json_server, serve_lamp
from recipes.service import serve_desk
from tests.support import (TrialCase, handoff_body, running, sample, scenario,
                           takeover_body, trial_flash_body, trial_issue_body)
from check_controller import ControllerLink


class TrialMountTests(TrialCase):
    def test_issue_binds_controller_and_keeps_paper_face_recipe_and_masks(self):
        issued = self.lab.prepare_paper()
        self.assertEqual(issued['state'], 'mounted')
        self.assertEqual(issued['controller_id'], 'ctrl-head')
        self.assertEqual(issued['mount'],
                         {'paper_id': 'TP', 'mount_id': 'mount:TP', 'face': 'front'})
        record = self.lab.read_controller()['record']
        self.assertEqual((record['paper_id'], record['recipe_id'], record['prepared'],
                          record['takeover'], record['sealed']),
                         ('TP', 'frozen:late-shift', None, None, False))
        snapshot = self.lab.main('/snapshot', {'paper_id': 'TP'})
        self.assertEqual(snapshot['recipe'], issued['recipe'])
        self.assertEqual(snapshot['old_station_can_fulfill'], True)

    def test_pending_mount_replay_keeps_controller_binding(self):
        body = sample()
        proof = self.lab.desk('/proof', body)
        recipe = self.lab.desk('/freeze', {'batch_id': proof['batch_id']})
        request = trial_issue_body(recipe)
        # Lose the first mount confirmation so the desk keeps a pending reservation.
        link = ControllerLink(self.lab.main_url)
        link.intercept_once('/mount', lambda body: True, lambda body, deliver: None)
        with running(json_server(('127.0.0.1', 0), link.forward)) as proxy:
            with running(serve_desk(self.lab.directory / 'desk-pending.sqlite', proxy, 0)) as desk:
                # The frozen recipe must exist in this desk database too.
                request_json(desk, '/proof', body)
                request_json(desk, '/freeze', {'batch_id': body['batch_id']})
                pending = request_json(desk, '/issue', request)
                self.assertEqual(pending['state'], 'mount_pending')
                self.assertEqual(pending['controller_id'], 'ctrl-head')
                # Same parameters continue the same reservation to a mounted paper.
                self.assertEqual(request_json(desk, '/issue', request)['state'], 'mounted')
                # While still pending, a changed controller id is a parameter conflict.
        link2 = ControllerLink(self.lab.main_url)
        link2.intercept_once('/mount', lambda body: True, lambda body, deliver: None)
        with running(json_server(('127.0.0.1', 0), link2.forward)) as proxy2:
            with running(serve_desk(self.lab.directory / 'desk-pending2.sqlite',
                                    proxy2, 0)) as desk2:
                request_json(desk2, '/proof', body)
                request_json(desk2, '/freeze', {'batch_id': body['batch_id']})
                self.assertEqual(request_json(desk2, '/issue', request)['state'],
                                 'mount_pending')
                self.assert_error(409, 'issue_parameters_conflict', request_json, desk2,
                                  '/issue', {**request, 'controller_id': 'other-head'})
                self.assert_error(
                    409, 'issue_parameters_conflict', request_json, desk2, '/issue',
                    {key: value for key, value in request.items() if key != 'controller_id'})

    def test_trial_paper_rejects_amendments_and_activation(self):
        issued = self.lab.prepare_paper()
        self.assert_error(409, 'trial_amendment_not_allowed', self.lab.desk, '/amend',
                          {'paper_id': 'TP', 'operation_id': 'A1', 'target': [2, 2]})
        self.assert_error(409, 'trial_amendment_not_allowed', self.lab.main, '/activate',
                          {'mount': issued['mount'], 'operation_id': 'A1',
                           'base_recipe_id': issued['recipe']['recipe_id'], 'target': [2, 2]})


class PreparedCutpointTests(TrialCase):
    def test_only_one_prepared_unflashed_command_waits_others(self):
        issued = self.lab.prepare_paper()
        worker, future, release = self.hold_prepare(issued)
        try:
            record = self.lab.read_controller()['record']
            self.assertEqual(record['prepared']['operation_id'], 'X')
            self.assertEqual(self.lab.read_controller()['sequence'], 0)
            failure = self.assert_error(202, 'flash_prepared_pending', self.lab.main,
                                        '/flash', trial_flash_body(issued, 'Y', 'full'))
            self.assertEqual(failure.extra, {'prepared_operation_id': 'X'})
        finally:
            release.set()
            flashed = future.result(timeout=5)
            worker.shutdown()
        self.assertEqual((flashed['dose'], flashed['station_id'], flashed['sequence']),
                         ([1, 0], 'main', 1))
        self.assertIsNone(self.lab.read_controller()['record']['prepared'])
        y = self.lab.main('/flash', trial_flash_body(issued, 'Y', 'full'))
        self.assertEqual(y['dose'], [2, 1])

    def test_prepared_request_replays_through_outcome_without_advancing(self):
        issued = self.lab.prepare_paper()
        worker, future, release = self.hold_prepare(issued)
        try:
            failure = self.assert_error(
                202, 'flash_prepared_pending', self.lab.main, '/outcome',
                {'mount': issued['mount'], 'kind': 'flash', 'operation_id': 'X'})
            self.assertEqual(failure.extra, {'prepared_operation_id': 'X'})
            self.assertEqual(self.lab.read_controller()['sequence'], 0)
            self.assert_error(404, 'operation_not_found', self.lab.main, '/outcome',
                              {'mount': issued['mount'], 'kind': 'flash',
                               'operation_id': 'unknown'})
        finally:
            release.set()
            future.result(timeout=5)
            worker.shutdown()
        settled = self.lab.main('/outcome',
                                {'mount': issued['mount'], 'kind': 'flash', 'operation_id': 'X'})
        self.assertEqual(settled['outcome']['state'], 'flashed')
        self.assertEqual(settled['outcome']['dose'], [1, 0])


class TakeoverTests(TrialCase):
    def test_replacement_adopts_lost_pulse_and_emits_only_once(self):
        issued = self.lab.prepare_paper()
        x_body = trial_flash_body(issued, 'X', 'left')
        x = self.lab.main('/flash', x_body)
        self.assertEqual((x['dose'], x['station_id']), ([1, 0], 'main'))
        backup = self.lab.backup()
        takeover = self.lab.station(backup, '/takeover', takeover_body(issued))
        self.assertEqual(takeover['at_sequence'], 1)
        self.assertEqual(takeover['station_id'], 'backup')
        self.assertEqual(self.lab.station(backup, '/takeover', takeover_body(issued)), takeover)
        self.assert_error(409, 'takeover_conflict', self.lab.station, backup, '/takeover',
                          takeover_body(issued, 'take-2'))
        replay = self.lab.station(backup, '/flash', x_body)
        self.assertEqual(replay, x)
        self.assertEqual(len(self.lab.read_controller()['events']), 1)
        outcome = self.lab.station(backup, '/outcome',
                                   {'mount': issued['mount'], 'kind': 'flash', 'operation_id': 'X'})
        self.assertEqual(outcome['outcome'], x)
        take_outcome = self.lab.station(backup, '/outcome',
                                        {'mount': issued['mount'], 'kind': 'takeover',
                                         'operation_id': 'take-1'})
        self.assertEqual(take_outcome['outcome'], takeover)
        self.assert_error(404, 'operation_not_found', self.lab.station, backup, '/outcome',
                          {'mount': issued['mount'], 'kind': 'takeover',
                           'operation_id': 'nope'})

    def test_old_station_cashes_its_prepared_cutpoint_but_not_new_numbers(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        worker, future, release = self.hold_prepare(issued, mask='full')
        try:
            backup = self.lab.backup()
            takeover = self.lab.station(backup, '/takeover', takeover_body(issued))
            self.assertEqual(takeover['at_sequence'], 0)
            # The published cutpoint says the old station can still cash X.
            snapshot = self.lab.main('/snapshot', {'paper_id': 'TP'})
            self.assertEqual(snapshot['old_station_can_fulfill'], True)
            self.assertEqual(snapshot['prepared_operation_id'], 'X')
            # Release the held main-station pulse: it is the one real emission.
            release.set()
            x_on_main = future.result(timeout=5)
        finally:
            worker.shutdown()
        self.assertEqual((x_on_main['dose'], x_on_main['station_id'],
                          x_on_main['sequence']), ([1, 1], 'main', 1))
        self.assertEqual(len(self.lab.read_controller()['events']), 1)
        # The replacement re-collects the same receipt for X, no second emission.
        x_replay = self.lab.station(backup, '/flash', trial_flash_body(issued, 'X', 'full'))
        self.assertEqual(x_replay, x_on_main)
        self.assertEqual(len(self.lab.read_controller()['events']), 1)
        # An old-station new number Z must not first emit, and the cutpoint is gone.
        z_failure = self.assert_error(409, 'station_taken_over', self.lab.main, '/flash',
                                      trial_flash_body(issued, 'Z', 'full'))
        self.assertEqual(z_failure.extra, {'old_station_can_fulfill': False,
                                           'prepared_operation_id': None})
        self.assertFalse(self.lab.main('/snapshot', {'paper_id': 'TP'})['old_station_can_fulfill'])
        # The backup completes the paper.
        y = self.lab.station(backup, '/flash', trial_flash_body(issued, 'Y', 'full'))
        self.assertEqual((y['dose'], y['station_id']), ([2, 2], 'backup'))
        self.assertEqual([event['station_id'] for event in self.lab.read_controller()['events']],
                         ['main', 'backup'])

    def test_backup_finishes_prepared_request_while_old_station_stays_down(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        # The main station prepares X then goes down before any pulse is emitted.
        worker, future = self.lab.prepare_cutpoint_with_dying_station(issued)
        try:
            with self.assertRaises(BusinessError):
                future.result(5)
            backup = self.lab.backup()
            self.lab.station(backup, '/takeover', takeover_body(issued))
            record = self.lab.read_controller()['record']
            self.assertEqual((record['prepared']['operation_id'],
                              self.lab.read_controller()['sequence']), ('X', 0))
        finally:
            worker.shutdown()
        # The backup alone completes the prepared X and then Y.
        x = self.lab.station(backup, '/flash', trial_flash_body(issued, 'X', 'full'))
        y = self.lab.station(backup, '/flash', trial_flash_body(issued, 'Y', 'full'))
        self.assertEqual((x['station_id'], y['station_id']), ('backup', 'backup'))
        self.assertEqual([event['station_id'] for event in self.lab.read_controller()['events']],
                         ['backup', 'backup'])

    def test_cross_controller_and_sealed_takeover_conflict(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        backup = self.lab.backup()
        self.assert_error(409, 'controller_binding_conflict', self.lab.station, backup,
                          '/takeover', takeover_body(issued, controller_id='other-head'))
        self.lab.main('/flash', trial_flash_body(issued, 'F1', 'full'))
        self.lab.main('/flash', trial_flash_body(issued, 'F2', 'full'))
        with running(serve_desk(self.lab.directory / 'desk.sqlite', self.lab.main_url, 0)) as desk2:
            request_json(desk2, '/develop', handoff_body(issued))
        self.assert_error(409, 'paper_sealed', self.lab.station, backup, '/takeover',
                          takeover_body(issued))


class ExactDoseTests(TrialCase):
    def test_new_flashes_keep_exact_fill_and_conflicting_params_rejected(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        rejected = self.lab.main('/flash', trial_flash_body(issued, 'bad-left', 'left'))
        self.assertEqual(rejected['reason'], 'unreachable_remaining')
        good = self.lab.main('/flash', trial_flash_body(issued, 'good', 'full'))
        self.assertEqual(good['dose'], [1, 1])
        self.assert_error(409, 'flash_parameters_conflict', self.lab.main, '/flash',
                          trial_flash_body(issued, 'good', 'left'))
        second = self.lab.main('/flash', trial_flash_body(issued, 'second', 'full'))
        self.assertEqual(second['dose'], [2, 2])


class TrialDevelopTests(TrialCase):
    def _finish_target(self, url, issued, operations):
        for operation_id, mask in operations:
            self.lab.station(url, '/flash', trial_flash_body(issued, operation_id, mask))

    def test_develop_waits_for_seal_evidence_then_signs_fixed_artifact(self):
        issued = self.lab.prepare_paper()
        self.lab.main('/flash', trial_flash_body(issued, 'X', 'left'))
        backup = self.lab.backup()
        self.lab.station(backup, '/takeover', takeover_body(issued))
        self.lab.station(backup, '/flash', trial_flash_body(issued, 'X', 'left'))
        self._finish_target(backup, issued, [('Y', 'full'), ('Z', 'full')])
        # A replacement lamp whose controller evidence cannot be fetched yet.
        held_backup = self.lab.lamp_with_held_controller_read(
            self.lab.directory / 'backup.sqlite')
        with running(serve_desk(self.lab.directory / 'desk.sqlite', held_backup, 0)) as desk:
            failure = self.assert_error(202, 'develop_evidence_pending', request_json,
                                        desk, '/develop', handoff_body(issued))
            self.assertEqual(failure.status, 202)
        self.assert_error(404, 'artifact_not_found', self.lab.desk, '/artifact',
                          {'artifact_id': 'artifact:D1'})
        with running(serve_desk(self.lab.directory / 'desk.sqlite', backup, 0)) as desk:
            signed = request_json(desk, '/develop', handoff_body(issued))
        self.assertEqual((signed['controller_id'], signed['takeover_id'],
                          signed['closed_sequence']), ('ctrl-head', 'take-1', 3))
        self.assertEqual([f['operation_id'] for f in signed['flashes']], ['X', 'Y', 'Z'])
        self.assertEqual([f['station_id'] for f in signed['flashes']],
                         ['main', 'backup', 'backup'])
        self.assertEqual([f['mask'] for f in signed['flashes']], ['left', 'full', 'full'])
        self.assertEqual([f['increment'] for f in signed['flashes']],
                         [[1, 0], [1, 1], [1, 1]])
        self.assertEqual(signed['dose'], [3, 2])
        with running(serve_desk(self.lab.directory / 'desk.sqlite', backup, 0)) as desk:
            self.assertEqual(request_json(desk, '/develop', handoff_body(issued)), signed)
            self.assertEqual(request_json(desk, '/artifact',
                                          {'artifact_id': signed['artifact_id']}), signed)

    def test_under_dose_and_wrong_evidence_are_409_not_202(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        self.lab.main('/flash', trial_flash_body(issued, 'F1', 'full'))
        with running(serve_desk(self.lab.directory / 'desk.sqlite',
                                self.lab.main_url, 0)) as desk:
            self.assert_error(409, 'paper_not_at_target', request_json, desk, '/develop',
                              handoff_body(issued))

    def test_trial_paper_without_takeover_signs_with_null_takeover(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        self.lab.main('/flash', trial_flash_body(issued, 'F1', 'full'))
        self.lab.main('/flash', trial_flash_body(issued, 'F2', 'full'))
        with running(serve_desk(self.lab.directory / 'desk.sqlite',
                                self.lab.main_url, 0)) as desk:
            signed = request_json(desk, '/develop', handoff_body(issued, 'develop-notake'))
        self.assertIsNone(signed['takeover_id'])
        self.assertEqual((signed['controller_id'], signed['closed_sequence']),
                         ('ctrl-head', 2))

    def test_seal_refuses_while_a_prepared_cutpoint_is_unflashed(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        worker, future, release = self.hold_prepare(issued, mask='full')
        try:
            # Target is otherwise reachable, but the prepared flash never emitted.
            with running(serve_desk(self.lab.directory / 'desk.sqlite',
                                    self.lab.main_url, 0)) as desk:
                failure = self.assert_error(202, 'develop_evidence_pending', request_json,
                                            desk, '/develop', handoff_body(issued))
                self.assertEqual(failure.status, 202)
        finally:
            release.set()
            future.result(timeout=5)
            worker.shutdown()

    def test_zero_target_seals_with_no_flashes(self):
        issued = self.lab.prepare_paper(target=(0, 0))
        with running(serve_desk(self.lab.directory / 'desk.sqlite',
                                self.lab.main_url, 0)) as desk:
            signed = request_json(desk, '/develop', handoff_body(issued, 'develop-zero'))
        self.assertEqual((signed['dose'], signed['closed_sequence'], signed['flashes']),
                         ([0, 0], 0, []))
        self.assert_error(409, 'paper_sealed', self.lab.main, '/flash',
                          trial_flash_body(issued, 'late', 'full'))


class ProtocolAndLocalFlashTests(TrialCase):
    def test_local_flash_works_for_trial_paper_without_recipe_id(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        local = self.lab.main('/local-flash', trial_flash_body(issued, 'L1', 'full', local=True))
        self.assertEqual(local['source'], 'local')
        self.assertEqual((local['dose'], local['station_id'], local['controller_id']),
                         ([1, 1], 'main', 'ctrl-head'))
        # Same-param local replay returns the same receipt.
        self.assertEqual(self.lab.main('/local-flash',
                                       trial_flash_body(issued, 'L1', 'full', local=True)), local)
        self.assertEqual(len(self.lab.read_controller()['events']), 1)

    def test_remote_flash_without_recipe_id_and_bad_fields_are_400(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        body = trial_flash_body(issued, 'bad', 'full')
        del body['recipe_id']
        self.assert_error(400, 'invalid_recipe_id', self.lab.main, '/flash', body)
        self.assert_error(400, 'invalid_mask', self.lab.main, '/flash',
                          {**trial_flash_body(issued, 'bad2', 'full'), 'mask': '   '})
        self.assert_error(400, 'invalid_operation_id', self.lab.main, '/flash',
                          {**trial_flash_body(issued, 'bad3', 'full'), 'operation_id': ''})

    def test_takeover_requires_known_mount_and_valid_fields(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        self.assert_error(404, 'lamp_paper_not_found', self.lab.main, '/takeover',
                          {'mount': {**issued['mount'], 'paper_id': 'GHOST'},
                           'controller_id': 'ctrl-head', 'takeover_id': 't'})
        self.assert_error(400, 'invalid_takeover_id', self.lab.main, '/takeover',
                          {**takeover_body(issued), 'takeover_id': ''})

    def test_flash_waits_when_controller_is_unavailable_then_succeeds(self):
        from contracts import Unavailable
        issued = self.lab.prepare_paper(target=(2, 2))
        link = ControllerLink(self.lab.controller_url)
        link.intercept_once('/read', lambda body: True,
                            lambda body, deliver: (_ for _ in ()).throw(Unavailable()))
        with running(json_server(('127.0.0.1', 0), link.forward)) as proxy:
            held_db = self.lab.directory / 'offline.sqlite'
            copy_database(self.lab.directory / 'main.sqlite', held_db)
            with running(serve_lamp(held_db, 0, 'main', proxy)) as station:
                failure = self.assert_error(503, 'controller_unavailable', request_json,
                                            station, '/flash',
                                            trial_flash_body(issued, 'F1', 'full'))
                self.assertEqual(failure.status, 503)
                # Nothing was prepared or emitted while the controller was unreachable.
                self.assertEqual(self.lab.read_controller()['sequence'], 0)
        # The same request number then succeeds against the healthy controller.
        good = self.lab.main('/flash', trial_flash_body(issued, 'F1', 'full'))
        self.assertEqual(good['dose'], [1, 1])
        self.assertEqual(len(self.lab.read_controller()['events']), 1)

    def test_late_request_not_prepared_before_takeover_cannot_emit_after(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        # A request that was never prepared on the old station before takeover.
        backup = self.lab.backup()
        self.lab.station(backup, '/takeover', takeover_body(issued))
        # The main station's new number Z was never prepared: it must not first emit.
        z = self.assert_error(409, 'station_taken_over', self.lab.main, '/flash',
                              trial_flash_body(issued, 'Z', 'full'))
        self.assertEqual(z.extra, {'old_station_can_fulfill': False,
                                   'prepared_operation_id': None})
        # The replacement station handles Z normally.
        good = self.lab.station(backup, '/flash', trial_flash_body(issued, 'Z', 'full'))
        self.assertEqual(good['station_id'], 'backup')
        self.assertEqual(len(self.lab.read_controller()['events']), 1)


class ReopenAndNormalTests(TrialCase):
    def test_reopened_backup_keeps_fixed_receipts(self):
        issued = self.lab.prepare_paper(target=(2, 2))
        backup_path = self.lab.directory / 'backup.sqlite'
        copy_database(self.lab.directory / 'main.sqlite', backup_path)
        with running(serve_lamp(backup_path, 0, 'backup', self.lab.controller_url)) as backup:
            self.lab.station(backup, '/takeover', takeover_body(issued))
            first = self.lab.station(backup, '/flash', trial_flash_body(issued, 'F1', 'full'))
            second = self.lab.station(backup, '/flash', trial_flash_body(issued, 'F2', 'full'))
        with running(serve_lamp(backup_path, 0, 'backup', self.lab.controller_url)) as backup:
            self.assertEqual(self.lab.station(backup, '/flash',
                                              trial_flash_body(issued, 'F1', 'full')), first)
            self.assertEqual(self.lab.station(backup, '/flash',
                                              trial_flash_body(issued, 'F2', 'full')), second)
            self.assertEqual(self.lab.station(backup, '/takeover', takeover_body(issued)),
                             {'state': 'taken_over', 'mount': issued['mount'],
                              'controller_id': 'ctrl-head', 'takeover_id': 'take-1',
                              'station_id': 'backup', 'at_sequence': 0})

    def test_normal_paper_flow_is_unchanged_alongside_trial_paper(self):
        body = sample()
        proof = self.lab.desk('/proof', body)
        recipe = self.lab.desk('/freeze', {'batch_id': proof['batch_id']})
        normal = self.lab.desk('/issue', {
            'recipe_id': recipe['recipe_id'], 'paper_id': 'NORMAL', 'face': 'front',
            'load_ref': 'tray-NORMAL'})
        self.assertNotIn('controller_id', normal)
        flash = self.lab.main('/flash', {
            'mount': normal['mount'], 'recipe_id': recipe['recipe_id'],
            'operation_id': 'N1', 'mask': 'left'})
        self.assertEqual(flash['dose'], [1, 0])
        self.assertNotIn('station_id', flash)
        snapshot = self.lab.main('/snapshot', {'paper_id': 'NORMAL'})
        self.assertNotIn('controller_id', snapshot)
        scenario('v9.trial_coexists_normal', {'paper': 'NORMAL'}, [1, 0], flash['dose'],
                 [1, 0], snapshot['dose'],
                 ['lamp/service.py', 'lamp/exposure.py', 'paper/issue.py'],
                 '普通纸不绑灯控器，沿用原闪令与快照字段。')
