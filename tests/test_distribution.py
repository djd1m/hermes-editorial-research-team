"""Portable package hygiene. This check also runs outside a Git checkout."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

class DistributionTests(unittest.TestCase):
    def test_private_plans_state_and_run_outputs_are_excluded_from_git(self):
        patterns = {line.strip() for line in (ROOT / '.gitignore').read_text().splitlines() if line.strip() and not line.startswith('#')}
        required = {'.hermes/', '.env', '.env.*', 'auth.json', 'credentials.json', 'state.db*', 'runs/', '__pycache__/', '.pytest_cache/', 'editorial-run/'}
        self.assertTrue(required.issubset(patterns), 'private goal plans, profile state and caches need explicit ignore rules')

    def test_bundled_skills_are_self_contained_and_have_portable_metadata(self):
        import re
        for name in ('agent-team-composition', 'editorial-team'):
            with self.subTest(skill=name):
                content = (ROOT / 'skills' / name / 'SKILL.md').read_text()
                front = content.split('---', 2)[1]
                description = re.search(r'^description: (.+)$', front, re.M).group(1).strip('"')
                self.assertLessEqual(len(description), 60)
                for field in ('name', 'version', 'author', 'license', 'platforms'):
                    self.assertRegex(front, r'(?m)^' + field + ': .+')
                for heading in ('When to Use', 'Pitfalls', 'Verification'):
                    self.assertIn('## ' + heading, content)
                related = re.search(r'^  related_skills: "([^"]*)"$', front, re.M).group(1)
                for target in related.split(', '):
                    self.assertTrue((ROOT / 'skills' / target / 'SKILL.md').is_file(), 'unbundled related skill ' + target)

if __name__ == '__main__': unittest.main()
