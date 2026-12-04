from contracts import Unavailable
from tests.support import WorkshopCase, amend_body, flash_body, handoff_body, scenario


class AmendmentTests(WorkshopCase):
    def test_committed_reply_lost_and_local_exposure_without_desk(self):
        paper = self.lab.prepare()
        request = amend_body(paper)
        self.lab.link.lose_next_reply('/activate')
        pending = self.lab.desk('/amend', request)
        self.assertEqual(pending['state'], 'pending')
        self.assertIsNone(pending['receipt'])
        self.assertIsNone(pending['outcome'])
        official = self.lab.lamp('/outcome', {'kind': 'amend', 'operation_id': 'A1'})['outcome']
        self.assertEqual((official['state'], official['dose'], official['at_sequence']),
                         ('accepted', [0, 0], 0))

        self.lab.stop_desk()
        local_body = {'mount': paper['mount'], 'mask': 'full', 'operation_id': 'local-1'}
        local = self.lab.lamp('/local-flash', local_body)
        self.assertEqual((local['recipe']['recipe_id'], local['dose']), ('amend:A1', [1, 1]))
        self.assertEqual(self.lab.lamp('/local-flash', local_body), local)
        self.lab.start_desk()
        status = self.lab.desk('/status', {'paper_id': 'P', 'operation_id': 'A1'})
        self.assertEqual(status['verified_dose'], [1, 1])
        self.assertEqual(status['recipe'], official['recipe'])
        self.assertEqual(status['amendment']['outcome'], official)
        receipt = status['amendment']['receipt']
        self.assertEqual(receipt, {'receipt_id': 'amend-receipt:A1', 'operation_id': 'A1',
                                  'paper_id': 'P', 'recipe_id': 'amend:A1',
                                  'at_sequence': 0, 'dose': [0, 0]})
        self.assertEqual(self.lab.desk('/amend', request), status['amendment'])
        scenario('v5', request, 'pending', pending['state'], {'receipt': [0, 0], 'actual': [1, 1]},
                 {'receipt': receipt['dose'], 'actual': status['verified_dose']},
                 ['lamp/activation.py', 'lamp/exposure.py', 'recipes/receipt.py', 'recipes/status.py'],
                 '改方先以零剂量成立；断开配方台后做一次全幅，只改变最新剂量。')

    def test_held_delivery_then_lost_commit_response_and_reopen(self):
        paper = self.lab.prepare()
        request = amend_body(paper)
        self.lab.link.hold_next('/activate')
        pending = self.lab.desk('/amend', request)
        self.assertIsNone(pending['receipt'])
        self.assertEqual(pending['state'], 'pending')
        self.assertIsNone(self.lab.lamp('/outcome', {'kind': 'amend', 'operation_id': 'A1'})['outcome'])
        status = self.lab.desk('/status', {'paper_id': 'P', 'operation_id': 'A1'})
        self.assertEqual(status['amendment'], pending)
        self.assertEqual(status['recipe'], paper['recipe'])
        self.assert_error(409, 'amendment_parameters_conflict', self.lab.desk, '/amend',
                          {**request, 'target': [3, 3]})
        self.assert_error(409, 'another_amendment_pending', self.lab.desk, '/amend',
                          {**request, 'operation_id': 'A2'})
        self.lab.link.lose_next_reply('/activate')
        with self.assertRaises(Unavailable):
            self.lab.release('/activate')
        self.lab.reopen()
        result = self.lab.desk('/amend', request)
        self.assertEqual(result['state'], 'accepted')
        outcome = self.lab.lamp('/outcome', {'kind': 'amend', 'operation_id': 'A1'})['outcome']
        self.assertEqual(result['outcome'], outcome)
        self.assertEqual(result['receipt']['recipe_id'], 'amend:A1')
        self.assertEqual(self.lab.desk('/amend', request), result)
        self.assert_error(409, 'amendment_parameters_conflict', self.lab.desk, '/amend',
                          {**request, 'target': [3, 3]})
        self.assertEqual(self.lab.snapshot(paper)['sequence'], 0)

    def test_flash_first_lost_reply_declines_amendment_and_completes_old_target(self):
        paper = self.lab.prepare()
        before = self.lab.desk('/status', {'paper_id': 'P'})
        self.assertEqual(before['verified_dose'], [0, 0])
        self.lab.link.lose_next_reply('/flash')
        with self.assertRaises(Unavailable):
            self.lab.flash(paper, 'F1', 'left')
        request = amend_body(paper)
        self.lab.link.lose_next_reply('/activate')
        pending = self.lab.desk('/amend', request)
        self.assertEqual(pending['state'], 'pending')
        self.assertIsNone(pending['receipt'])
        self.lab.reopen()
        status = self.lab.desk('/status', {'paper_id': 'P', 'operation_id': 'A1'})
        rejection = status['amendment']
        self.assertEqual(rejection['state'], 'rejected')
        self.assertIsNone(rejection['receipt'])
        self.assertEqual(rejection['outcome']['reason'], 'unreachable_target')
        self.assertEqual(rejection['outcome']['dose'], [1, 0])
        self.assertEqual(status['recipe'], paper['recipe'])
        self.assertEqual(self.lab.desk('/amend', request), rejection)
        original = self.lab.flash(paper, 'F1', 'left')
        self.assertEqual((original['sequence'], original['dose']), (1, [1, 0]))
        self.assertEqual(self.lab.flash(paper, 'F2')['dose'], [2, 1])
        self.assertEqual(self.lab.flash(paper, 'F3')['dose'], [3, 2])
        artifact = self.lab.desk('/develop', handoff_body(paper))
        self.assertEqual(artifact['dose'], [3, 2])
        self.assertEqual(artifact['recipe'], paper['recipe'])
        self.assertEqual([flash['operation_id'] for flash in artifact['flashes']], ['F1', 'F2', 'F3'])
        scenario('v5.flash_first', {'amend': request, 'actual_before': [1, 0]}, 'rejected',
                 rejection['state'], [3, 2], artifact['dose'],
                 ['lamp/activation.py', 'lamp/dose.py', 'recipes/amend.py', 'finish/intake.py'],
                 '余量 (1,2) 无精确走法；保持旧方后两次全幅得到 (3,2)。')

    def test_amendment_first_rejects_held_old_left_and_held_old_full(self):
        paper = self.lab.prepare()
        for operation_id, mask in [('old-left', 'left'), ('old-full', 'full')]:
            self.lab.link.hold_next('/flash')
            with self.assertRaises(Unavailable):
                self.lab.flash(paper, operation_id, mask)
        result = self.lab.desk('/amend', amend_body(paper))
        self.assertEqual(result['state'], 'accepted')
        self.assertEqual(result['receipt']['dose'], [0, 0])
        for operation_id in ['old-left', 'old-full']:
            stale = self.lab.release('/flash')
            self.assertEqual(stale, {'state': 'rejected', 'operation_id': operation_id,
                                     'reason': 'stale_recipe'})
        self.assertEqual(self.lab.snapshot(paper)['flashes'], [])
        current = result['outcome']['recipe']
        self.assertEqual(self.lab.flash(paper, 'new-1', recipe=current)['dose'], [1, 1])
        self.assertEqual(self.lab.flash(paper, 'new-2', recipe=current)['dose'], [2, 2])
        artifact = self.lab.desk('/develop', handoff_body(paper))
        self.assertEqual(artifact['recipe'], current)
        self.assertEqual(artifact['dose'], [2, 2])
        self.assertEqual([flash['operation_id'] for flash in artifact['flashes']], ['new-1', 'new-2'])
        scenario('v6', {'target': [2, 2], 'held': ['old-left', 'old-full']}, 'stale_recipe',
                 stale['reason'], [2, 2], artifact['dose'],
                 ['lamp/activation.py', 'lamp/exposure.py', 'lamp/journal.py', 'finish/manifest.py'],
                 '旧全幅几何上仍可行也不能首次实闪；两次新方全幅恰达目标。')

    def test_committed_old_command_can_replay_after_amendment(self):
        paper = self.lab.prepare()
        original = self.lab.flash(paper, 'already-full')
        self.assertEqual(original['dose'], [1, 1])
        result = self.lab.desk('/amend', amend_body(paper))
        current = result['outcome']['recipe']
        self.assertEqual(result['state'], 'accepted')
        self.assertEqual(self.lab.flash(paper, 'already-full'), original)
        self.assertEqual(self.lab.flash(paper, 'never-flashed')['reason'], 'stale_recipe')
        self.assertEqual(self.lab.flash(paper, 'already-completed-dose', recipe=current)['dose'], [2, 2])
        self.assertEqual(self.lab.snapshot(paper)['sequence'], 2)
        self.assert_error(409, 'flash_parameters_conflict', self.lab.send, '/flash',
                          flash_body(paper, 'already-full', recipe=current))
