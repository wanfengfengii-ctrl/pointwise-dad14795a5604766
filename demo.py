from pathlib import Path
from tempfile import TemporaryDirectory

from lamp.http import request_json
from lamp.service import serve_lamp
from recipes.service import serve_desk
from tests.support import amend_body, flash_body, handoff_body, issue_body, running, sample, scenario


def main():
    proof_input = sample()
    with TemporaryDirectory(prefix='darkroom-demo-') as directory:
        storage = Path(directory)
        with running(serve_lamp(storage / 'lamp.sqlite', 0)) as lamp:
            with running(serve_desk(storage / 'desk.sqlite', lamp, 0)) as desk:
                proof = request_json(desk, '/proof', proof_input)
                recipe = request_json(desk, '/freeze', {'batch_id': proof['batch_id']})
                paper = request_json(desk, '/issue', issue_body(recipe, 'DEMO-P'))
                left = request_json(lamp, '/flash', flash_body(paper, 'demo-left', 'left'))
                amendment = request_json(desk, '/amend', amend_body(paper, 'demo-amend', (2, 1)))
                current = amendment['outcome']['recipe']
                full = request_json(lamp, '/flash', flash_body(paper, 'demo-full', recipe=current))
                signed = request_json(desk, '/develop', handoff_body(paper, 'demo-handoff'))
        with running(serve_lamp(storage / 'lamp.sqlite', 0)) as lamp:
            with running(serve_desk(storage / 'desk.sqlite', lamp, 0)) as desk:
                original = request_json(desk, '/artifact', {'artifact_id': signed['artifact_id']})

    expected = [[1, 0], [2, 1]]
    actual = [left['dose'], full['dose']]
    expected_handoff = {'dose': [2, 1], 'recipe_ids': ['frozen:late-shift', 'amend:demo-amend']}
    actual_handoff = {'dose': original['dose'],
                      'recipe_ids': [flash['recipe']['recipe_id'] for flash in original['flashes']]}
    if (proof['target'] != [3, 2] or paper['state'] != 'mounted' or amendment['state'] != 'accepted'
            or actual != expected or actual_handoff != expected_handoff or original != signed):
        raise AssertionError('demo did not produce the expected original developed artifact')
    scenario('v8.mixed_recipe_history', {'proof': proof_input, 'amended_target': [2, 1]},
             expected, actual, expected_handoff, actual_handoff,
             ['calibration/targets.py', 'paper/issue.py', 'lamp/exposure.py', 'lamp/activation.py',
              'finish/intake.py', 'finish/manifest.py', 'finish/archive.py'],
             '13−10=3，12−10=2；一左为 (1,0)，改方后一全幅累加为 (2,1)。重开读取签交原件。')
    print(f"已复领 {original['artifact_id']}，实际曝光 {original['dose']}，实闪 {len(original['flashes'])} 次。")


if __name__ == '__main__':
    main()
