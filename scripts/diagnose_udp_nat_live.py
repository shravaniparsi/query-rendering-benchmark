"""Bounded UDP/NAT diagnosis and small transport exchange, never study acquisition."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_route_readiness_live import candidate, HELPER, verify_permission
from scripts.offhost_connectivity import check_pair, manifest, network_state, node_name, private_ip

OUTPUT = ROOT / 'ci-artifacts/udp-nat-diagnostic.json'
MARKER = 'QRL_UDP_NAT_EVIDENCE '
NETCHECK_FIELDS = ('UDP', 'IPv4', 'IPv6', 'MappingVariesByDestIP', 'GlobalV4', 'GlobalV6',
                   'UPnP', 'PMP', 'PCP', 'PreferredDERP')
PROBES = 10


def permission():
    value = verify_permission()
    value['purpose'] = 'UDP/NAT diagnosis and transport-only exchange'
    return value


def mask(text):
    return re.sub(r'(?:tskey-[\w-]+|gh[pousr]_[\w]+|github_pat_[\w]+)', '[redacted]', text)


def command(args, timeout, stdout_limit=32768):
    """Retain bounded diagnostics, never shell expansion or environment output."""
    started = time.monotonic()
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        raw = result.stdout.encode()
        return {'status': 'completed', 'returncode': result.returncode,
                'elapsed_s': time.monotonic() - started, 'stdout_bytes': len(raw),
                'stdout_sha256': hashlib.sha256(raw).hexdigest(),
                'stdout': mask(result.stdout[:stdout_limit]), 'stdout_truncated': len(raw) > stdout_limit,
                'stderr': mask(result.stderr[:2000])}
    except (OSError, subprocess.SubprocessError) as error:
        return {'status': 'failed', 'error_type': type(error).__name__, 'error': mask(str(error)[:500]),
                'elapsed_s': time.monotonic() - started}


def filtered_netcheck(result):
    """Unknown/missing tri-state fields remain unknown, never converted to false."""
    retained = {key: value for key, value in result.items() if key != 'stdout'}
    retained.update(fields={name: None for name in NETCHECK_FIELDS}, reported_fields=[])
    if result.get('status') != 'completed' or result.get('returncode') != 0 or result.get('stdout_truncated'):
        retained['parse_status'] = 'unavailable'
        return retained
    try:
        value = json.loads(result['stdout'])
        if not isinstance(value, dict):
            raise ValueError('netcheck JSON object required')
        for key in NETCHECK_FIELDS:
            if key in value:
                field = value[key]
                if field is not None and type(field) not in (str, bool, int):
                    raise ValueError('unexpected netcheck field type')
                if isinstance(field, str) and len(field) > 200:
                    raise ValueError('netcheck field bound')
                retained['fields'][key] = field
                retained['reported_fields'].append(key)
        retained['parse_status'] = 'parsed'
    except (ValueError, TypeError) as error:
        retained['parse_status'] = 'failed'
        retained['parse_error'] = mask(str(error)[:300])
    return retained


def filtered_firewall(result):
    retained = {key: value for key, value in result.items() if key != 'stdout'}
    lines = result.get('stdout', '').splitlines()
    keep = re.compile(r'^\s*(?:-P |-[N] |table |chain |policy )|policy (?:accept|drop)|41641|3478|tailscale|ts-(?:input|forward|postrouting)|udp.*(?:DROP|REJECT|drop|reject)')
    retained.update(observed_line_count=len(lines), relevant_lines=[line[:1000] for line in lines if keep.search(line)][:80],
                    interpretation='Read-only host rules; absence of a matching line does not exclude upstream filtering.')
    return retained


def diagnostics():
    return {
        'netcheck': filtered_netcheck(command(['tailscale', 'netcheck', '--format=json'], 15)),
        'listener': command(['sudo', '-n', 'ss', '-H', '-l', '-u', '-n', '-p', 'sport = :41641'], 5),
        'iptables': filtered_firewall(command(['sudo', '-n', 'iptables', '-S'], 5)),
        'nft': filtered_firewall(command(['sudo', '-n', 'nft', 'list', 'ruleset'], 5)),
        'interpretation': 'CLI netcheck uses a separate UDP socket; STUN success alone does not establish peer reachability.'
    }


def check_remote(own, value):
    check_pair(own, value['local'])
    if value.get('purpose') != 'UDP/NAT diagnosis and transport-only exchange':
        raise ValueError('unexpected peer diagnostic purpose')
    if value.get('candidate_sha256') != hashlib.sha256(HELPER.read_bytes()).hexdigest():
        raise ValueError('peer helper differs')
    if value.get('route') not in ('direct', 'relay', 'peer-relay', 'unknown'):
        raise ValueError('peer route label missing')


def payload(run, index):
    return {'run_id': run, 'index': index, 'payload': 'qrl-transport-diagnostic-only'}


def exchange(own, selected, report):
    """Relay is permitted for this diagnostic only; never changes measurement gates."""
    peer_ip = private_ip(selected['peer']['TailscaleIPs'])
    peer_name = selected['peer']['HostName']
    local = {'local': own, 'purpose': 'UDP/NAT diagnosis and transport-only exchange',
             'candidate_sha256': hashlib.sha256(HELPER.read_bytes()).hexdigest(), 'route': selected['route']}
    if own['role'] == 'target':
        received, completed = set(), []

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                super().setup()
                self.connection.settimeout(3)

            def log_message(self, *args):
                pass

            def reply(self, code, value):
                raw = json.dumps(value).encode()
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.client_address[0] != peer_ip:
                    self.reply(403, {'error': 'unexpected peer'})
                    return
                if self.path == '/diagnostic-manifest':
                    self.reply(200, local)
                    return
                match = re.fullmatch(r'/diagnostic-probe/([0-9])', self.path)
                if not match:
                    self.reply(404, {'error': 'unexpected path'})
                    return
                index = int(match[1])
                if index in received:
                    self.reply(409, {'error': 'duplicate probe'})
                    return
                received.add(index)
                self.reply(200, payload(own['run_id'], index))

            def do_POST(self):
                try:
                    if self.client_address[0] != peer_ip or self.path != '/diagnostic-finish':
                        raise ValueError('unexpected peer or path')
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 8192:
                        raise ValueError('body bound')
                    value = json.loads(self.rfile.read(size))
                    check_remote(own, value)
                    if received != set(range(PROBES)):
                        raise ValueError('incomplete transport probes')
                    report['network_after_transport'] = network_state(own['overlay_name'], peer_name, timeout=5)
                    self.reply(200, {'completed': True, 'probes': PROBES})
                    completed.append(value)
                except (ValueError, KeyError, OSError, subprocess.SubprocessError):
                    self.reply(400, {'error': 'invalid completion'})

        server = HTTPServer((private_ip(selected['self']['TailscaleIPs']), 8765), Handler)
        server.timeout = 1
        deadline = time.monotonic() + 90
        try:
            while not completed and time.monotonic() < deadline:
                server.handle_request()
            if not completed:
                raise TimeoutError('observer did not complete bounded transport diagnosis')
            report['probe_ids'] = sorted(received)
            return completed[0]
        finally:
            server.server_close()
    base = f'http://{peer_ip}:8765'
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 90
    while True:
        try:
            with opener.open(base + '/diagnostic-manifest', timeout=3) as response:
                remote = json.load(response)
            break
        except HTTPError:
            raise
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)
    check_remote(own, remote)
    rows = []
    for index in range(PROBES):
        if time.monotonic() >= deadline:
            raise TimeoutError('bounded transport diagnosis exceeded')
        with opener.open(base + f'/diagnostic-probe/{index}', timeout=3) as response:
            value = json.load(response)
        if value != payload(own['run_id'], index):
            raise ValueError('transport response mismatch')
        rows.append(value)
    report['probes'] = rows
    report['network_after_transport'] = network_state(own['overlay_name'], peer_name, timeout=5)
    request = Request(base + '/diagnostic-finish', data=json.dumps(local).encode(),
                      headers={'Content-Type': 'application/json'})
    with opener.open(request, timeout=5) as response:
        if json.load(response) != {'completed': True, 'probes': PROBES}:
            raise ValueError('target did not acknowledge all probes')
    return remote


def run(role):
    identity = permission()
    for key in ('ACTIONS_ID_TOKEN_REQUEST_URL', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'GH_TOKEN', 'GITHUB_TOKEN'):
        os.environ.pop(key, None)
    run_id = os.environ['GITHUB_RUN_ID'] + '0'
    own = manifest(role, run_id, '1', os.environ['GITHUB_SHA'])
    peer = node_name(run_id, '1', 'observer' if role == 'target' else 'target')
    report = {'version': 'udp-nat-live-v1', 'identity': identity, 'local': own,
              'candidate_sha256': hashlib.sha256(HELPER.read_bytes()).hexdigest(),
              'diagnostic_status': 'started', 'stage': 'passive-peer-discovery',
              'readiness': {}, 'direct_ready': False, 'transport_passed': False}
    OUTPUT.parent.mkdir(exist_ok=True)
    try:
        report['initial_network'] = network_state(own['overlay_name'], peer, timeout=120)
        report['stage'] = 'network-diagnostics'
        report['diagnostics'] = diagnostics()
        report['stage'] = 'original-readiness-helper'
        try:
            report['candidate_returned_network'] = candidate.await_direct(own['overlay_name'], peer, timeout=30, record=report['readiness'])
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            report['readiness_error'] = {'type': type(error).__name__, 'message': mask(str(error)[:500])}
        report['stage'] = 'continued-bounded-probing'
        selected = network_state(own['overlay_name'], peer, timeout=5)
        report['network_before_continued_probe'] = selected
        # This is a distinct, predeclared diagnostic phase, not an unchanged retry.
        report['continued_probe'] = command(['tailscale', 'ping', '--c', '10', '--timeout', '2s',
                                             '--until-direct=true', private_ip(selected['peer']['TailscaleIPs'])], 25)
        selected = network_state(own['overlay_name'], peer, timeout=5)
        report['network_before_transport'] = selected
        report['peer_endpoint_changes'] = command(['tailscale', 'debug', 'peer-endpoint-changes',
                                                   private_ip(selected['peer']['TailscaleIPs'])], 5, stdout_limit=16384)
        report['direct_ready'] = selected['route'] == 'direct'
        report['stage'] = 'transport-only-exchange'
        report['remote'] = exchange(own, selected, report)
        report.update(transport_passed=True, diagnostic_status='completed', stage='complete')
        report['direct_after_transport'] = report['network_after_transport']['route'] == 'direct'
    except Exception as error:
        report.update(diagnostic_status='failed', error_type=type(error).__name__, error=mask(str(error)[:500]))
        raise
    finally:
        OUTPUT.write_text(json.dumps(report, indent=2) + '\n')


def emit(role):
    files = {}
    for name in ('udp-nat-diagnostic.json', 'registration-auth-key.json', 'network-registration.json', 'network-cleanup.json'):
        path = ROOT / 'ci-artifacts' / name
        if path.exists():
            raw = path.read_bytes()
            if len(raw) > 262144:
                raise ValueError('diagnostic size bound')
            files[name] = {'sha256': hashlib.sha256(raw).hexdigest(), 'value': json.loads(raw)}
    value = {'version': 'udp-nat-log-envelope-v1', 'run_id': os.environ['GITHUB_RUN_ID'],
             'source_commit': os.environ['GITHUB_SHA'], 'role': role, 'files': files}
    text = json.dumps(value, separators=(',', ':'))
    if re.search(r'tskey-(?:auth|api|client)-|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}', text):
        raise ValueError('credential-shaped evidence refused')
    print(MARKER + text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('verify', 'run', 'emit'))
    parser.add_argument('--role', choices=('target', 'observer'), required=True)
    args = parser.parse_args()
    if args.action == 'verify':
        print(json.dumps(permission()))
    elif args.action == 'run':
        run(args.role)
    else:
        emit(args.role)


if __name__ == '__main__':
    main()
