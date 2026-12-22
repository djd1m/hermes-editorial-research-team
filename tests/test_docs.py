import unittest
import json
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs'


class HTMLInventory(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class DocumentationTests(unittest.TestCase):
    def test_svg_preview_is_safe_accessible_and_links_local_page(self):
        path = DOCS / 'interactive' / 'architecture.svg'
        self.assertTrue(path.is_file(), 'SVG preview is missing')
        root = ET.parse(path).getroot()
        ns = {'s': 'http://www.w3.org/2000/svg'}
        self.assertIsNotNone(root.find('s:title', ns))
        self.assertIsNotNone(root.find('s:desc', ns))
        self.assertFalse(root.findall('.//s:script', ns))
        self.assertFalse(root.findall('.//s:foreignObject', ns))
        links = [e.get('href') or e.get('{http://www.w3.org/1999/xlink}href') for e in root.findall('.//s:a', ns)]
        self.assertIn('index.html', links)
        for element in root.iter():
            for key, value in element.attrib.items():
                self.assertNotIn('://', value, (key, value))
                self.assertFalse(key.lower().startswith('on'), key)

    def test_interactive_page_has_offline_keyboard_and_fallback_contract(self):
        path = DOCS / 'interactive' / 'index.html'
        self.assertTrue(path.is_file(), 'interactive page is missing')
        text = path.read_text(encoding='utf-8')
        page = HTMLInventory()
        page.feed(text)
        self.assertEqual({a.get('data-mode') for t, a in page.tags if t == 'button' and a.get('data-mode')}, {'architecture', 'run', 'acceptance'})
        nodes = [a for t, a in page.tags if t == 'button' and a.get('data-detail')]
        self.assertGreaterEqual(len(nodes), 5)
        self.assertTrue(any(t == 'noscript' for t, _ in page.tags))
        for token in ('prefers-reduced-motion', 'ArrowRight', 'ArrowLeft', 'aria-live', 'focus-visible'):
            self.assertIn(token, text)
        for tag, attrs in page.tags:
            for name in ('src', 'href'):
                value = attrs.get(name, '')
                self.assertFalse(value.startswith(('http:', 'https:', '//')), (tag, value))

    def test_candidate_docs_describe_commands_and_limits(self):
        files = ['README-v2.md', 'SECURITY-v2.md', 'COMPATIBILITY-v2.md']
        for name in files:
            self.assertTrue((DOCS / name).is_file(), f'{name} is missing')
        readme, security, compatibility = [(DOCS / name).read_text(encoding='utf-8') for name in files]
        for command in ('plan', 'doctor', 'run', 'accept', 'resume', 'status'):
            self.assertIn(f'team_runner.py {command}', readme)
        for term in ('approval_digest', 'plan_digest', 'process_ok', 'inherit_profile', 'architecture.svg', 'interactive/index.html', 'local-fixture-verified', 'Codex Responses', 'skills=[]'):
            self.assertIn(term, readme)
        self.assertNotIn('CODE NOT YET VERIFIED', readme)
        for term in ('sandbox', 'MCP', 'root', 'fallback'):
            self.assertIn(term, security)
        for term in ('Cloud.ru', 'loopback', 'Codex Responses', 'native'):
            self.assertIn(term, compatibility)

    def test_root_preset_is_portable_valid_v2_and_has_local_tasks(self):
        from team_runtime.config import load_team
        team = load_team(ROOT / 'team.json')
        self.assertEqual(len(team['routes']), 1)
        self.assertEqual(next(iter(team['routes'].values()))['mode'], 'inherit_profile')
        for role in team['roles'].values():
            self.assertTrue((ROOT / role['task_ref']).is_file())
            self.assertEqual(role['skills'], [])
        plugin = json.loads((ROOT / 'plugin.json').read_text(encoding='utf-8'))
        self.assertEqual(plugin['version'], '0.2.0')


if __name__ == '__main__':
    unittest.main()
