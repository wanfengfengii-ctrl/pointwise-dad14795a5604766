from tests.support import WorkshopCase, flash_body, scenario


class ExposureTests(WorkshopCase):
    def test_original_flash_replays_after_progress(self):
        paper = self.lab.prepare()
        first = self.lab.flash(paper, 'F1', 'left')
        self.assertEqual(first['dose'], [1, 0])
        self.assertEqual(self.lab.flash(paper, 'F1', 'left'), first)
        second = self.lab.flash(paper, 'F2')
        self.assertEqual(second['dose'], [2, 1])
        self.assertEqual(self.lab.flash(paper, 'F2'), second)
        self.assertEqual(len(self.lab.snapshot(paper)['flashes']), 2)
        final = self.lab.flash(paper, 'F3')
        self.assertEqual(final['dose'], [3, 2])
        self.assertEqual(self.lab.flash(paper, 'F1', 'left'), first)
        self.assert_error(409, 'flash_parameters_conflict', self.lab.send, '/flash',
                          flash_body(paper, 'F1', 'full'))
        snapshot = self.lab.snapshot(paper)
        cumulative = [entry['dose'] for entry in snapshot['flashes']]
        self.assertEqual(cumulative, [[1, 0], [2, 1], [3, 2]])
        self.assertEqual([entry['flash_id'] for entry in snapshot['flashes']],
                         [first['flash_id'], second['flash_id'], final['flash_id']])
        scenario('v3', {'mask_order': ['left', 'full', 'full'], 'replayed': ['F1', 'F2']},
                 [[1, 0], [2, 1], [3, 2]], cumulative, [3, 2], snapshot['dose'],
                 ['lamp/exposure.py', 'lamp/dose.py', 'lamp/journal.py', 'lamp/view.py'],
                 '逐项相加 (1,0)、(1,1)、(1,1)，复领未增加任何项。')

    def test_wrong_mount_cannot_expose_correct_paper(self):
        paper = self.lab.prepare()
        wrong = flash_body(paper, 'bad-mount', 'left')
        wrong['mount'] = {**wrong['mount'], 'mount_id': 'mount:other'}
        result = self.lab.send('/flash', wrong)
        self.assertEqual(result['reason'], 'mount_mismatch')
        self.assertNotIn('flash_id', result)
        snapshot = self.lab.snapshot(paper)
        self.assertEqual((snapshot['dose'], snapshot['flashes']), ([0, 0], []))
        self.assertEqual(self.lab.flash(paper, 'valid-left', 'left')['dose'], [1, 0])
        self.assertEqual(self.lab.flash(paper, 'full-1')['dose'], [2, 1])
        self.assertEqual(self.lab.flash(paper, 'full-2')['dose'], [3, 2])

    def test_local_and_remote_flash_protect_exact_remaining_dose(self):
        paper = self.lab.prepare((2, 2))
        local = {'mount': paper['mount'], 'operation_id': 'local-left', 'mask': 'left'}
        rejected = self.lab.lamp('/local-flash', local)
        self.assertEqual(rejected['reason'], 'unreachable_remaining')
        self.assertNotIn('flash_id', rejected)
        remote = self.lab.flash(paper, 'remote-left', 'left')
        self.assertEqual(remote['reason'], 'unreachable_remaining')
        self.assertNotIn('flash_id', remote)
        self.assertEqual(self.lab.snapshot(paper)['dose'], [0, 0])
        full = self.lab.flash(paper, 'valid-full')
        self.assertEqual(full['dose'], [1, 1])
        self.assertEqual(self.lab.snapshot(paper)['sequence'], 1)
        scenario('v4', {'target': [2, 2], 'attempt': 'left'}, 'unreachable_remaining',
                 rejected['reason'], [1, 1], full['dose'],
                 ['lamp/exposure.py', 'lamp/dose.py', 'calibration/targets.py'],
                 '左闪后余量 (1,2)，两次全幅将超左区；未实闪时用一次全幅得到 (1,1)。')

    def test_nonunit_masks_require_exact_path(self):
        body = {'batch_id': 'coarse', 'zero': 0, 'readings': {'left': 3, 'right': 3},
                'masks': [{'name': 'even', 'increment': [2, 2]},
                          {'name': 'right-heavy', 'increment': [1, 3]},
                          {'name': 'left-two', 'increment': [2, 0]}]}
        _, recipe = self.lab.proof_and_freeze(body)
        paper = self.lab.issue(recipe)
        blocked = self.lab.flash(paper, 'even-dead-end', 'even')
        self.assertEqual(blocked['reason'], 'unreachable_remaining')
        self.assertEqual(self.lab.flash(paper, 'right-heavy', 'right-heavy')['dose'], [1, 3])
        self.assertEqual(self.lab.flash(paper, 'left-two', 'left-two')['dose'], [3, 3])
