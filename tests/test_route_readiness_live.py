from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import check_route_readiness_live as live


class ReadinessLiveContracts(unittest.TestCase):
    def test_acquisition_enabled_or_unset_is_rejected_before_network_auth(self):
        for main, qualification in [('true', 'false'), ('false', 'true'), ('', 'false'), ('false', '')]:
            with patch.dict(os.environ, {'QRL_MAIN_ENABLED': main, 'QRL_QUALIFICATION_ENABLED': qualification}), patch.object(live, 'context') as context:
                with self.assertRaises(ValueError):
                    live.verify_permission()
                context.assert_not_called()

    def test_cross_source_same_kernel_and_unready_peers_rejected(self):
        own = {'run_id': '1230', 'run_attempt': '1', 'source_commit': 'a' * 40,
               'role': 'observer', 'overlay_name': 'qrl-1230-1-observer', 'kernel_boot_sha256': 'b' * 64}
        remote = {'local': {**own, 'role': 'target', 'overlay_name': 'qrl-1230-1-target',
                            'kernel_boot_sha256': 'c' * 64},
                  'readiness_status': 'passed', 'route': 'direct',
                  'candidate_sha256': hashlib.sha256(live.HELPER.read_bytes()).hexdigest()}
        live.check_remote(own, remote)
        for key, value in [('source_commit', 'd' * 40), ('kernel_boot_sha256', 'b' * 64), ('role', 'observer')]:
            changed = deepcopy(remote); changed['local'][key] = value
            with self.assertRaises(ValueError):
                live.check_remote(own, changed)
        for key, value in [('readiness_status', 'failed'), ('route', 'relay'), ('candidate_sha256', '0' * 64)]:
            with self.assertRaises(ValueError):
                live.check_remote(own, {**remote, key: value})

    def test_failed_readiness_retains_stage_and_never_exchanges_http(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'evidence.json'
            with patch.dict(os.environ, {'GITHUB_RUN_ID': '123', 'GITHUB_SHA': 'a' * 40}), \
                 patch.object(live, 'OUTPUT', out), patch.object(live, 'verify_permission', return_value={}), \
                 patch.object(live, 'manifest', return_value={'overlay_name': 'qrl-1230-1-target'}), \
                 patch.object(live, 'network_state', return_value={'route': 'unknown'}), \
                 patch.object(live.candidate, 'await_direct', side_effect=ValueError('direct unavailable')), \
                 patch.object(live, 'exchange') as exchange:
                with self.assertRaises(ValueError):
                    live.run('target')
                exchange.assert_not_called()
            report = json.loads(out.read_text())
            self.assertEqual(report['status'], 'failed')
            self.assertEqual(report['stage'], 'candidate-readiness-before-any-http')
            self.assertEqual(report['initial_network']['route'], 'unknown')

    def test_evidence_allowlist_excludes_private_daemon_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); (root / 'ci-artifacts').mkdir()
            (root / 'ci-artifacts/private-daemon.txt').write_text('must not be emitted')
            (root / 'ci-artifacts/network-cleanup.json').write_text('{"verified_absent": true}')
            with patch.object(live, 'ROOT', root), patch.dict(os.environ, {'GITHUB_RUN_ID': '123', 'GITHUB_SHA': 'a' * 40}), patch('builtins.print') as printed:
                live.emit('target')
            value = json.loads(printed.call_args.args[0].removeprefix(live.MARKER))
            self.assertEqual(set(value['files']), {'network-cleanup.json'})


if __name__ == '__main__':
    unittest.main()
