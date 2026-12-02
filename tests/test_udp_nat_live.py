from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import diagnose_udp_nat_live as live


class UDPDiagnosticContracts(unittest.TestCase):
    def test_partial_netcheck_preserves_unknowns(self):
        value = {'status': 'completed', 'returncode': 0, 'stdout_truncated': False,
                 'stdout': json.dumps({'UDP': True, 'MappingVariesByDestIP': '', 'UPnP': None})}
        result = live.filtered_netcheck(value)
        self.assertEqual(result['parse_status'], 'parsed')
        self.assertIs(result['fields']['UDP'], True)
        self.assertEqual(result['fields']['MappingVariesByDestIP'], '')
        self.assertIsNone(result['fields']['UPnP'])
        self.assertIsNone(result['fields']['IPv6'])
        self.assertNotIn('IPv6', result['reported_fields'])

    def test_failed_netcheck_is_unavailable_not_udp_false(self):
        result = live.filtered_netcheck({'status': 'failed', 'error_type': 'TimeoutExpired'})
        self.assertEqual(result['parse_status'], 'unavailable')
        self.assertIsNone(result['fields']['UDP'])
        bad = live.filtered_netcheck({'status': 'completed', 'returncode': 0, 'stdout': 'not-json'})
        self.assertEqual(bad['parse_status'], 'failed')

    def test_wrong_peer_or_source_rejected_even_when_relay_allowed(self):
        own = {'run_id': '1230', 'run_attempt': '1', 'source_commit': 'a' * 40, 'role': 'observer',
               'overlay_name': 'qrl-1230-1-observer', 'kernel_boot_sha256': 'b' * 64}
        remote = {'local': {**own, 'role': 'target', 'overlay_name': 'qrl-1230-1-target',
                            'kernel_boot_sha256': 'c' * 64},
                  'purpose': 'UDP/NAT diagnosis and transport-only exchange', 'route': 'relay',
                  'candidate_sha256': hashlib.sha256(live.HELPER.read_bytes()).hexdigest()}
        live.check_remote(own, remote)
        for field, value in [('source_commit', 'd' * 40), ('run_id', '9990'), ('kernel_boot_sha256', 'b' * 64)]:
            wrong = deepcopy(remote); wrong['local'][field] = value
            with self.assertRaises(ValueError):
                live.check_remote(own, wrong)

    def test_failed_readiness_remains_failed_when_relay_transport_passes(self):
        selected = {'route': 'relay', 'self': {'TailscaleIPs': ['100.64.0.1']},
                    'peer': {'TailscaleIPs': ['100.64.0.2'], 'HostName': 'qrl-1230-1-observer'}}
        def fail_readiness(*args, **kwargs):
            kwargs['record'].update(status='failed', samples=[], probes=[])
            raise live.candidate.RouteReadinessError('no direct route')
        def exchange(own, network, report):
            report['network_after_transport'] = selected
            return {'local': {'role': 'observer'}}
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'report.json'
            with patch.dict(os.environ, {'GITHUB_RUN_ID': '123', 'GITHUB_SHA': 'a' * 40}), \
                 patch.object(live, 'OUTPUT', out), patch.object(live, 'permission', return_value={'benchmark_measurements': False}), \
                 patch.object(live, 'manifest', return_value={'overlay_name': 'qrl-1230-1-target'}), \
                 patch.object(live, 'network_state', return_value=selected), patch.object(live, 'diagnostics', return_value={}), \
                 patch.object(live.candidate, 'await_direct', side_effect=fail_readiness), \
                 patch.object(live, 'command', return_value={'returncode': 1, 'stdout': 'DERP pong'}), \
                 patch.object(live, 'exchange', side_effect=exchange):
                live.run('target')
            result = json.loads(out.read_text())
            self.assertEqual(result['diagnostic_status'], 'completed')
            self.assertEqual(result['readiness']['status'], 'failed')
            self.assertEqual(result['readiness_error']['type'], 'RouteReadinessError')
            self.assertIs(result['direct_ready'], False)
            self.assertIs(result['transport_passed'], True)
            self.assertIs(result['direct_after_transport'], False)

    def test_emission_allows_only_report_and_receipts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); (root / 'ci-artifacts').mkdir()
            (root / 'ci-artifacts/private-daemon.log').write_text('must never appear')
            (root / 'ci-artifacts/udp-nat-diagnostic.json').write_text('{"diagnostic_status": "failed"}')
            with patch.object(live, 'ROOT', root), patch.dict(os.environ, {'GITHUB_RUN_ID': '123', 'GITHUB_SHA': 'a' * 40}), patch('builtins.print') as output:
                live.emit('target')
            value = json.loads(output.call_args.args[0].removeprefix(live.MARKER))
            self.assertEqual(set(value['files']), {'udp-nat-diagnostic.json'})

    def test_firewall_output_keeps_policy_and_udp_rules_only(self):
        result = live.filtered_firewall({'status': 'completed', 'stdout': '-P INPUT DROP\n-A INPUT -p udp --dport 41641 -j ACCEPT\n-A INPUT -p tcp --dport 12345 -j ACCEPT\n'})
        self.assertEqual(len(result['relevant_lines']), 2)
        self.assertNotIn('stdout', result)


if __name__ == '__main__':
    unittest.main()
