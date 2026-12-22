"""v2 replacements for the five v1 runner regressions (no executable v1 path)."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent
ENTRY = ROOT / 'scripts/team_runner.py'


class TeamRunnerTests(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, str(ENTRY), *args], cwd=ROOT, capture_output=True, text=True, timeout=5)

    def test_command_presents_new_subcommands_not_v1_flags(self):
        result = self.cli('--help')
        self.assertEqual(result.returncode, 0)
        self.assertIn('{plan,doctor,run,accept,resume,status}', result.stdout)
        self.assertNotIn('--ignore-user-config', result.stdout)

    def test_missing_approval_cannot_report_success(self):
        result = self.cli('run', '--team', 'team.json', '--output', 'unused')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'USAGE')

    def test_v1_codex_invocation_is_rejected(self):
        result = self.cli('--role', 'researcher', '--prompt', 'never-read', '--output', 'unused', '--run')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('never-read', result.stderr + result.stdout)

    def test_public_runner_has_no_loopback_test_flag(self):
        result = self.cli('doctor', '--team', 'team.json', '--test-mode')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)['error']['code'], 'USAGE')

    def test_valid_plan_succeeds_without_resolving_hermes(self):
        result = self.cli('plan', '--team', 'team.json')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(json.loads(result.stdout)['plan_digest']), 64)


if __name__ == '__main__':
    unittest.main()
