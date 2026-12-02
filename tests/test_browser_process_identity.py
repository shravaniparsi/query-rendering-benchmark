import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from experiments.issue_dashboard import loaded_browser


class BrowserProcessIdentityContracts(unittest.TestCase):
    def sample(self, name='headless_shell', cgroup='/qrl_browser_observer'):
        return {'status': 'passed', 'monotonic_s': 1.0, 'disappeared_tasks': [],
                'processes': {
                    '10:2.0': {'identity': {'pid': 10, 'created_epoch_s': 2.0, 'name': 'node'}},
                    '11:3.0': {'identity': {'pid': 11, 'created_epoch_s': 3.0, 'name': name}}},
                'tasks': [{'pid': 11, 'created_epoch_s': 3.0, 'name': name, 'tid': 11,
                           'allowed_cpus': [1], 'expected_cpus': [1], 'matches': True,
                           'unified_cgroup': cgroup}]}

    def browser(self, folder):
        browser = loaded_browser.LoadedBrowser.__new__(loaded_browser.LoadedBrowser)
        browser.directory = Path(folder); browser.pid = 10; browser.created = 2.0; browser.cpu = 1
        return browser

    def test_only_pinned_browser_names_satisfy_coverage(self):
        for name in ('chrome', 'chrome-headless-shell', 'headless_shell'):
            with self.subTest(name=name):
                self.assertTrue(loaded_browser.has_chromium_process(self.sample(name)))
        for name in ('node', 'chrome_crashpad', 'chrome_crashpad_handler', 'not-chrome',
                     'fake-headless_shell', 'headless', 'chromium', '', None):
            with self.subTest(name=name):
                self.assertFalse(loaded_browser.has_chromium_process(self.sample(name)))

    def test_headless_shell_passes_containment_without_failure_output(self):
        sample = self.sample(); node = Mock(); node.create_time.return_value = 2.0
        with tempfile.TemporaryDirectory() as folder, patch.object(loaded_browser.psutil, 'Process', return_value=node), \
                patch.object(loaded_browser, 'tree', return_value=sample) as tree:
            self.assertIs(self.browser(folder).sample(), sample)
            tree.assert_called_once_with(10, [1])
            self.assertFalse(Path(folder, 'browser-budget-failure.json').exists())

    def test_crashpad_only_fails_and_retains_exact_sample(self):
        sample = self.sample('chrome_crashpad_handler'); node = Mock(); node.create_time.return_value = 2.0
        with tempfile.TemporaryDirectory() as folder, patch.object(loaded_browser.psutil, 'Process', return_value=node), \
                patch.object(loaded_browser, 'tree', return_value=sample):
            with self.assertRaisesRegex(RuntimeError, 'loaded Chromium tree missing'):
                self.browser(folder).sample()
            self.assertEqual(json.loads(Path(folder, 'browser-budget-failure.json').read_text()), sample)

    def test_bad_cpuset_fails_despite_valid_browser_and_retains_sample(self):
        sample = self.sample(cgroup='/wrong-cgroup'); node = Mock(); node.create_time.return_value = 2.0
        with tempfile.TemporaryDirectory() as folder, patch.object(loaded_browser.psutil, 'Process', return_value=node), \
                patch.object(loaded_browser, 'tree', return_value=sample):
            with self.assertRaisesRegex(RuntimeError, 'browser CPU or kernel cpuset containment differs'):
                self.browser(folder).sample()
            self.assertEqual(json.loads(Path(folder, 'browser-budget-failure.json').read_text()), sample)


if __name__ == '__main__':
    unittest.main()
