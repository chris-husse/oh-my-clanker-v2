"""Tests of omc/terminals/verify/SKILL.md, the /verify terminal: its `args:` input and the held-run protocol (a gate log
whose last line is `OMC_HOLD <dir>` is a run held on purpose, never stuck, never killed). Run from the repository root:
UV_PROJECT_ENVIRONMENT=.cache/venv uv run --frozen python -I -X pycache_prefix=.cache/pycache omc/tools/test_omc_verify_skill.py"""
import os
import re
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SKILL = os.path.join(REPO, 'omc', 'terminals', 'verify', 'SKILL.md')


def skill_text():
    with open(SKILL, encoding='utf-8') as f:
        return f.read()


def flat(text):
    """The text with every run of whitespace one space, so a sentence wrapped over lines is found as one."""
    return re.sub(r'\s+', ' ', text)


class VerifySkillTest(unittest.TestCase):
    def test_args_input_is_documented(self):
        text = skill_text()
        self.assertRegex(text, r'`args: <ARGS>`')
        self.assertIn('just omc gate run verify <ARGS>', flat(text))

    def test_held_run_marker_and_briefing_are_named(self):
        text = skill_text()
        self.assertIn('OMC_HOLD <dir>', text)
        self.assertIn('omc/bin/verify.hold.md', text)

    def test_held_run_is_confined_to_the_targets_directory(self):
        text = flat(skill_text())
        self.assertIn('<root>/target/', text)
        self.assertIn('`needs_user`', text)

    def test_stuck_detection_excludes_a_held_run(self):
        text = flat(skill_text())
        self.assertIn('stuck-detection is suspended while that line is last', text)
        self.assertIn('never killed', text)

    def test_a_held_run_keeps_one_verify_slot(self):
        self.assertIn('keeps its `verify` slot', flat(skill_text()))


if __name__ == '__main__':
    unittest.main()
