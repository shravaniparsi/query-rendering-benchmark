import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import arm_software_preflight as preflight


class ARMSoftwarePreflightContracts(unittest.TestCase):
    def environment(self):
        return {'GITHUB_REPOSITORY': preflight.REPOSITORY, 'GITHUB_SHA': 'a' * 40,
                'QRL_ARM_PREFLIGHT_SHA': 'a' * 40, 'GITHUB_EVENT_NAME': 'workflow_dispatch',
                'GITHUB_REF': 'refs/heads/main', 'GITHUB_WORKFLOW_REF': preflight.WORKFLOW,
                'GITHUB_ACTIONS': 'true', 'RUNNER_OS': 'Linux', 'RUNNER_ARCH': 'ARM64',
                'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1',
                'QRL_MAIN_ENABLED': 'false', 'QRL_QUALIFICATION_ENABLED': 'false'}

    def api(self):
        api = Mock(repository=preflight.REPOSITORY)
        api.require_public.return_value = {'id': 1447601875}
        return api

    def test_context_binds_source_main_workflow_arch_and_disabled_study(self):
        actual = preflight.context(self.api(), self.environment())
        self.assertFalse(actual['study_acquisition'])
        self.assertEqual(actual['network_nodes'], 0)
        for name, wrong in (('QRL_ARM_PREFLIGHT_SHA', 'b' * 40), ('QRL_MAIN_ENABLED', 'true'),
                            ('QRL_QUALIFICATION_ENABLED', 'true'), ('RUNNER_ARCH', 'X64'),
                            ('GITHUB_RUN_ATTEMPT', '2'), ('GITHUB_EVENT_NAME', 'schedule'),
                            ('GITHUB_WORKFLOW_REF', preflight.REPOSITORY + '/other.yml@refs/heads/main')):
            with self.subTest(name=name):
                env = self.environment(); env[name] = wrong
                with self.assertRaises(ValueError):
                    preflight.context(self.api(), env)

    def test_context_refuses_other_repository_identity(self):
        api = self.api(); api.require_public.return_value = {'id': 1}
        with self.assertRaises(ValueError):
            preflight.context(api, self.environment())

    def test_pinned_artifact_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(preflight, 'ROOT', Path(folder)), \
                patch.object(preflight, 'PINS', {'model.json': preflight.sha(b'original')}):
            Path(folder, 'model.json').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'frozen model/training bytes differ'):
                preflight.pinned_artifacts()

    def test_exact_replay_failure_is_retained_and_blocks_later_contracts(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(preflight, 'ROOT', Path(folder)), \
                patch.object(preflight, 'checked_permission', return_value={'source_commit': 'a' * 40}), \
                patch.object(preflight, 'bounded_command', return_value={
                    'status': 'completed', 'returncode': 1, 'stderr': 'exact replay differs'}) as command:
            with self.assertRaisesRegex(ValueError, 'did not replay exactly'):
                preflight.run()
            saved = json.loads(Path(folder, 'ci-artifacts/arm-software-preflight.json').read_text())
            self.assertEqual(saved['status'], 'failed')
            self.assertEqual(saved['stage'], 'exact-development-fit')
            self.assertFalse(saved['study_acquisition'])
            self.assertEqual(command.call_count, 1)

    def test_emit_has_exact_allowlist_and_hashes(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(preflight, 'ROOT', Path(folder)), \
                patch.dict(preflight.os.environ, self.environment(), clear=True):
            directory = Path(folder, 'ci-artifacts'); directory.mkdir()
            raw = b'{"status":"failed"}\n'
            (directory / 'arm-software-preflight.json').write_bytes(raw)
            (directory / 'unrelated-secret.json').write_text('{"value":"not for publication"}')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                preflight.emit()
            value = json.loads(output.getvalue().removeprefix(preflight.MARKER))
            self.assertEqual(set(value['files']), {'arm-software-preflight.json'})
            self.assertEqual(value['files']['arm-software-preflight.json']['sha256'], preflight.sha(raw))


if __name__ == '__main__':
    unittest.main()
