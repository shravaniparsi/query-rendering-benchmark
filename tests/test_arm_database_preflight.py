from copy import deepcopy
import unittest
from unittest.mock import Mock

from scripts import arm_database_preflight as preflight


class ARMDatabasePreflightContracts(unittest.TestCase):
    def environment(self):
        return {'GITHUB_REPOSITORY': preflight.REPOSITORY, 'GITHUB_SHA': 'a' * 40,
                'QRL_ARM_DATABASE_SHA': 'a' * 40, 'GITHUB_EVENT_NAME': 'workflow_dispatch',
                'GITHUB_REF': 'refs/heads/main', 'GITHUB_WORKFLOW_REF': preflight.WORKFLOW,
                'GITHUB_ACTIONS': 'true', 'RUNNER_OS': 'Linux', 'RUNNER_ARCH': 'ARM64',
                'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1',
                'QRL_MAIN_ENABLED': 'false', 'QRL_QUALIFICATION_ENABLED': 'false'}

    def api(self):
        api = Mock(repository=preflight.REPOSITORY)
        api.require_public.return_value = {'id': 1447601875}
        return api

    def settings(self):
        return {'version': 'PostgreSQL 18.0 (Debian 18.0-1.pgdg13+3) on aarch64-unknown-linux-gnu, compiled by gcc, 64-bit',
                'server_version_num': '180000', 'fsync': 'on', 'full_page_writes': 'on', 'synchronous_commit': 'on'}

    def test_permission_refuses_wrong_source_runner_workflow_or_enabled_acquisition(self):
        value = preflight.context(self.api(), self.environment())
        self.assertFalse(value['study_acquisition']); self.assertEqual(value['network_nodes'], 0)
        for name, wrong in (('QRL_ARM_DATABASE_SHA', 'b' * 40), ('RUNNER_ARCH', 'X64'),
                            ('GITHUB_RUN_ATTEMPT', '2'), ('GITHUB_EVENT_NAME', 'schedule'),
                            ('GITHUB_WORKFLOW_REF', preflight.REPOSITORY + '/other.yml@refs/heads/main'),
                            ('QRL_MAIN_ENABLED', 'true'), ('QRL_QUALIFICATION_ENABLED', 'true')):
            with self.subTest(name=name):
                env = self.environment(); env[name] = wrong
                with self.assertRaises(ValueError):
                    preflight.context(self.api(), env)
        api = self.api(); api.require_public.return_value = {'id': 1}
        with self.assertRaises(ValueError):
            preflight.context(api, self.environment())

    def test_native_image_requires_arm_and_the_exact_index_separately_from_config(self):
        image = {'Id': 'sha256:' + '1' * 64, 'Architecture': 'arm64', 'Os': 'linux',
                 'RepoDigests': ['postgres@' + preflight.INDEX_DIGEST]}
        value = preflight.validate_image(image, image['Id'])
        self.assertEqual(value['verified_index_digest'], preflight.INDEX_DIGEST)
        self.assertNotEqual(value['image_config_digest'], value['expected_arm_manifest_digest'])
        for field, wrong in (('Id', 'sha256:' + '2' * 64), ('Architecture', 'amd64'),
                             ('Os', 'windows'), ('RepoDigests', ['postgres@sha256:' + '3' * 64])):
            altered = dict(image); altered[field] = wrong
            with self.subTest(field=field), self.assertRaises(ValueError):
                preflight.validate_image(altered, image['Id'])

    def test_server_version_architecture_and_all_durability_settings_are_required(self):
        preflight.validate_settings(self.settings())
        for field, wrong in (('server_version_num', '180001'), ('version', 'PostgreSQL 18.0 on x86_64-pc-linux-gnu'),
                             ('fsync', 'off'), ('full_page_writes', 'off'), ('synchronous_commit', 'off')):
            altered = self.settings(); altered[field] = wrong
            with self.subTest(field=field), self.assertRaises(ValueError):
                preflight.validate_settings(altered)

    def test_budget_requires_exact_root_and_every_recorded_thread_on_one_cpu(self):
        sample = {'status': 'passed', 'processes': {'10:2.0': {'identity': {'pid': 10, 'name': 'postgres', 'created_epoch_s': 2.0}}},
                  'tasks': [{'pid': 10, 'allowed_cpus': [1], 'expected_cpus': [1], 'matches': True}]}
        self.assertEqual(preflight.validate_budget(sample, 10, 1)['pid'], 10)
        cases = []
        altered = deepcopy(sample); altered['tasks'][0]['allowed_cpus'] = [0, 1]; cases.append(altered)
        altered = deepcopy(sample); altered['tasks'] = []; cases.append(altered)
        altered = deepcopy(sample); altered['processes']['10:2.0']['identity']['pid'] = 11; cases.append(altered)
        altered = deepcopy(sample); altered['processes']['10:2.0']['identity']['name'] = 'unrelated'; cases.append(altered)
        for altered in cases:
            with self.assertRaises(ValueError):
                preflight.validate_budget(altered, 10, 1)

    def test_transaction_result_mismatch_still_rolls_back(self):
        class Cursor:
            def __init__(self):
                self.statements = []
                self.rows = iter([(1,), tuple(self_outer.settings().values())])
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, statement): self.statements.append(statement)
            def fetchone(self): return next(self.rows)
            def fetchall(self): return [(2, 'wrong')]
        self_outer = self
        cursor = Cursor(); connection = Mock(); connection.cursor.return_value = cursor
        with self.assertRaisesRegex(ValueError, 'transaction result differs'):
            preflight.smoke(connection)
        self.assertEqual(cursor.statements[-1], 'ROLLBACK')
        self.assertFalse(any(statement.startswith('COMMIT') for statement in cursor.statements))


if __name__ == '__main__':
    unittest.main()
