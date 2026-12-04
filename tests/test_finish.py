from contracts import Unavailable
from tests.support import WorkshopCase, amend_body, flash_body, handoff_body, scenario


class FinishTests(WorkshopCase):
    def test_premature_handoff_does_not_create_an_artifact(self):
        paper = self.lab.prepare((2, 2))
        exposure = self.lab.flash(paper, 'one-full')
        self.assertEqual(exposure['dose'], [1, 1])
        body = handoff_body(paper)
        self.assert_error(409, 'paper_not_at_target', self.lab.desk, '/develop', body)
        self.assert_error(404, 'artifact_not_found', self.lab.desk, '/artifact',
                          {'artifact_id': 'artifact:D1'})
        status = self.lab.desk('/status', {'paper_id': 'P'})
        self.assertEqual((status['state'], status['artifact_id']), ('mounted', None))
        self.assertEqual(self.lab.flash(paper, 'second-full')['dose'], [2, 2])
        artifact = self.lab.desk('/develop', body)
        self.assertEqual((artifact['state'], artifact['dose']), ('signed', [2, 2]))
        scenario('v7', {'target': [2, 2], 'dose_at_first_handoff': [1, 1]}, 'mounted',
                 status['state'], [2, 2], artifact['dose'],
                 ['lamp/view.py', 'finish/qualification.py', 'finish/intake.py', 'finish/archive.py'],
                 '一次全幅只到 (1,1)，两次才可完成显影签交。')

    def test_wrong_mount_then_handoff_uses_only_matching_flashes(self):
        paper = self.lab.prepare((2, 2))
        wrong = flash_body(paper, 'wrong-mount')
        wrong['mount'] = {**wrong['mount'], 'mount_id': 'mount:wrong'}
        self.assertEqual(self.lab.send('/flash', wrong)['reason'], 'mount_mismatch')
        self.lab.flash(paper, 'right-1')
        self.assert_error(409, 'paper_not_at_target', self.lab.desk, '/develop', handoff_body(paper))
        self.assert_error(409, 'mount_mismatch', self.lab.desk, '/develop',
                          {'mount': wrong['mount'], 'handoff_id': 'wrong-handoff'})
        self.lab.flash(paper, 'right-2')
        artifact = self.lab.desk('/develop', handoff_body(paper))
        self.assertEqual([flash['operation_id'] for flash in artifact['flashes']], ['right-1', 'right-2'])
        self.assertEqual(artifact['dose'], [2, 2])

    def test_handoff_waits_for_pending_recipe_then_checks_new_target(self):
        paper = self.lab.prepare((2, 2))
        self.lab.flash(paper, 'F1')
        self.lab.flash(paper, 'F2')
        self.lab.link.hold_next('/activate')
        amend = self.lab.desk('/amend', amend_body(paper, target=(3, 2)))
        self.assertEqual(amend['state'], 'pending')
        self.assert_error(409, 'amendment_pending', self.lab.desk, '/develop', handoff_body(paper))
        self.assert_error(404, 'artifact_not_found', self.lab.desk, '/artifact',
                          {'artifact_id': 'artifact:D1'})
        self.lab.link.lose_next_reply('/activate')
        with self.assertRaises(Unavailable):
            self.lab.release('/activate')
        self.assert_error(409, 'paper_not_at_target', self.lab.desk, '/develop', handoff_body(paper))
        active = self.lab.desk('/status', {'paper_id': 'P'})['recipe']
        self.assertEqual(active['target'], [3, 2])
        self.assertEqual(self.lab.flash(paper, 'F3', 'left', recipe=active)['dose'], [3, 2])
        self.assertEqual(self.lab.desk('/develop', handoff_body(paper))['recipe'], active)

    def test_signed_history_keeps_original_recipe_and_number_after_reopen(self):
        paper = self.lab.prepare()
        left = self.lab.flash(paper, 'left-A', 'left')
        request = amend_body(paper, 'change-A', (2, 1))
        amended = self.lab.desk('/amend', request)
        current = amended['outcome']['recipe']
        full = self.lab.flash(paper, 'full-A', recipe=current)
        body = handoff_body(paper, 'develop-A')
        original = self.lab.desk('/develop', body)
        self.assertEqual(original['dose'], [2, 1])
        self.assertEqual(original['recipe'], current)
        self.assertEqual(original['receipt']['last_flash_sequence'], 2)
        self.assertEqual(original['receipt']['recipe_id'], 'amend:change-A')
        history_ids = [flash['recipe']['recipe_id'] for flash in original['flashes']]
        self.assertEqual(history_ids, ['frozen:late-shift', 'amend:change-A'])
        self.assertEqual([entry['flash_id'] for entry in original['flashes']],
                         [left['flash_id'], full['flash_id']])
        self.assertEqual([entry['mask_batch_id'] for entry in original['flashes']],
                         ['late-shift', 'late-shift'])

        paper_b = self.lab.prepare((2, 2), paper_id='P-B', batch_id='other-shift')
        self.lab.flash(paper_b, 'first-B')
        self.lab.flash(paper_b, 'second-B')
        other = self.lab.desk('/develop', handoff_body(paper_b, 'develop-B'))
        self.assertEqual((other['dose'], other['recipe']['batch_id']), ([2, 2], 'other-shift'))
        for _ in range(2):
            self.lab.reopen()
            retrieved = self.lab.desk('/artifact', {'artifact_id': 'artifact:develop-A'})
            self.assertEqual(retrieved, original)
            self.assertEqual(self.lab.desk('/artifact', {'artifact_id': 'artifact:develop-B'}), other)
            self.assertEqual(self.lab.desk('/amend', request), amended)
            self.assertEqual(self.lab.desk('/develop', body), original)
            status = self.lab.desk('/status', {'paper_id': 'P', 'operation_id': 'change-A'})
            self.assertEqual((status['state'], status['mount'], status['verified_dose'], status['artifact_id']),
                             ('handed_off', paper['mount'], [2, 1], 'artifact:develop-A'))
            self.assertEqual(status['amendment'], amended)
            self.assertEqual(self.lab.snapshot(paper)['recipe'], current)
            self.assert_error(404, 'artifact_not_found', self.lab.desk, '/artifact',
                              {'artifact_id': 'artifact:unknown'})
        self.assert_error(409, 'handoff_parameters_conflict', self.lab.desk, '/develop',
                          handoff_body(paper_b, 'develop-A'))
        self.assert_error(409, 'paper_not_mounted', self.lab.desk, '/amend',
                          amend_body(paper, 'too-late', (3, 2)))
        scenario('v8', {'handoff': body, 'recipe_change': request},
                 ['frozen:late-shift', 'amend:change-A'], history_ids, [2, 1], retrieved['dose'],
                 ['lamp/view.py', 'finish/intake.py', 'finish/manifest.py', 'finish/archive.py'],
                 '一左加一全幅为 (2,1)。A 先签，B 后签；重开仍按各自原号取件。')
