from tests.support import WorkshopCase, issue_body, sample, scenario


class PreparationTests(WorkshopCase):
    def test_proof_freeze_and_mount(self):
        body = sample()
        proof, recipe = self.lab.proof_and_freeze(body)
        issued = self.lab.issue(recipe)
        snapshot = self.lab.snapshot(issued)
        mount = {'paper_id': 'P', 'mount_id': 'mount:P', 'face': 'front'}
        self.assertEqual(proof['reading'], {'zero': 10, 'left': 13, 'right': 12})
        self.assertEqual(proof['target'], [3, 2])
        self.assertEqual(proof['masks'][0], {'batch_id': 'late-shift', 'name': 'full', 'increment': [1, 1]})
        self.assertEqual(recipe['batch_id'], 'late-shift')
        self.assertEqual(recipe['masks'], proof['masks'])
        self.assertEqual(issued, {'state': 'mounted', 'mount': mount, 'recipe': recipe, 'load_ref': 'tray-P'})
        self.assertEqual(snapshot['recipe'], recipe)
        self.assertEqual(snapshot['mount'], mount)
        self.assertEqual(snapshot['dose'], [0, 0])
        scenario('v1', body, [3, 2], proof['target'], mount, snapshot['mount'],
                 ['calibration/catalog.py', 'recipes/freeze.py', 'paper/issue.py', 'lamp/activation.py'],
                 '13−10=3，12−10=2；一左两全幅可达，装入后实闪仍为空。')

    def test_missing_reading_cannot_freeze(self):
        body = sample()
        body.update(zero=0, readings={'left': 1})
        self.assert_error(400, 'missing_reading', self.lab.desk, '/proof', body)
        self.assert_error(404, 'qualified_proof_not_found', self.lab.desk, '/freeze',
                          {'batch_id': body['batch_id']})
        self.assert_error(404, 'frozen_recipe_not_found', self.lab.desk, '/issue',
                          issue_body({'recipe_id': 'frozen:late-shift'}))

    def test_explicit_zero_can_correct_returned_batch(self):
        body = sample()
        body.update(zero=0, readings={'left': 1, 'right': None})
        self.assert_error(400, 'missing_reading', self.lab.desk, '/proof', body)
        body['readings']['right'] = 0
        proof, recipe = self.lab.proof_and_freeze(body)
        self.assertEqual(proof['target'], [1, 0])
        issued = self.lab.issue(recipe)
        self.assertEqual(self.lab.flash(issued, 'zero-left', 'left')['dose'], [1, 0])
        self.assertEqual(self.lab.snapshot(issued)['recipe']['target'], [1, 0])
        scenario('v2.zero_reading', body, [1, 0], proof['target'], [1, 0],
                 self.lab.snapshot(issued)['dose'], ['calibration/strip.py', 'calibration/targets.py',
                 'calibration/catalog.py', 'lamp/exposure.py'], '缺测退回；右区实测零时一左可达。')

    def test_unreachable_target_and_invalid_masks_are_returned(self):
        body = sample('second-batch')
        body['readings'] = {'left': 21, 'right': 21}
        self.assert_error(422, 'unreachable_target', self.lab.desk, '/proof', body)
        body['masks'] *= 2
        self.assert_error(400, 'duplicate_mask', self.lab.desk, '/proof', body)
        body['masks'] = [{'name': 'full', 'increment': [0, 0]}]
        self.assert_error(400, 'empty_mask', self.lab.desk, '/proof', body)
        self.assert_error(404, 'qualified_proof_not_found', self.lab.desk, '/freeze',
                          {'batch_id': body['batch_id']})

    def test_mask_origin_across_batches(self):
        first = sample()
        _, original = self.lab.proof_and_freeze(first)
        _, other = self.lab.proof_and_freeze(sample('second-batch'))
        self.assertEqual(other['masks'][0]['increment'], [2, 2])
        first['masks'][0]['increment'] = [2, 2]
        self.assert_error(409, 'qualified_batch_immutable', self.lab.desk, '/proof', first)
        issued = self.lab.issue(original)
        self.assertEqual(self.lab.snapshot(issued)['recipe'], original)
        flash = self.lab.flash(issued, 'origin-full')
        self.assertEqual((flash['mask_batch_id'], flash['dose']), ('late-shift', [1, 1]))

    def test_mount_reply_loss_replays_reserved_identity(self):
        _, recipe = self.lab.proof_and_freeze(sample())
        body = issue_body(recipe)
        self.lab.link.lose_next_reply('/mount')
        pending = self.lab.desk('/issue', body)
        self.assertEqual(pending['state'], 'mount_pending')
        self.assertEqual(self.lab.snapshot(pending)['mount'], pending['mount'])
        self.assert_error(409, 'issue_parameters_conflict', self.lab.desk, '/issue',
                          {**body, 'load_ref': 'other-load'})
        self.lab.reopen()
        installed = self.lab.desk('/issue', body)
        self.assertEqual(installed, {**pending, 'state': 'mounted'})
        self.lab.reopen()
        status = self.lab.desk('/status', {'paper_id': 'P'})
        self.assertEqual((status['state'], status['mount'], status['recipe']),
                         ('mounted', installed['mount'], recipe))
        self.assert_error(409, 'paper_already_issued', self.lab.desk, '/issue', body)
