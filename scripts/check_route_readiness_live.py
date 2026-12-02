"""One two-role cold-start readiness check; no application or study acquisition."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.request import Request, build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.offhost_connectivity import check_pair, manifest, network_state, node_name, private_ip
from scripts.public_network_check import context
from experiments.study_design.public_github import GitHub

HELPER = ROOT / 'repairs/direct-route-readiness-v1/route_readiness.py'
spec = importlib.util.spec_from_file_location('route_readiness_candidate', HELPER)
candidate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(candidate)
OUTPUT = ROOT / 'ci-artifacts/readiness-validation.json'
MARKER = 'QRL_READINESS_EVIDENCE '


def verify_permission():
    if os.environ.get('QRL_MAIN_ENABLED') != 'false' or os.environ.get('QRL_QUALIFICATION_ENABLED') != 'false':
        raise ValueError('both acquisition gates must remain explicitly false')
    identity = context(GitHub(os.environ['GITHUB_REPOSITORY'], os.environ['GH_TOKEN']), os.environ)
    identity.update(purpose='two-role cold-start readiness only', application_started=False,
                    database_started=False, browser_started=False, qualification=False,
                    study_acquisition=False, max_nodes=2, automatic_retry=False)
    return identity


def check_remote(own, value):
    check_pair(own, value['local'])
    if value.get('readiness_status') != 'passed' or value.get('route') != 'direct':
        raise ValueError('peer has not independently passed direct readiness')
    if value.get('candidate_sha256') != hashlib.sha256(HELPER.read_bytes()).hexdigest():
        raise ValueError('peer candidate differs')


def exchange(own, selected, ready):
    """Exchange identity only after both roles independently invoke readiness."""
    peer_ip = private_ip(selected['peer']['TailscaleIPs'])
    local = {'local': own, 'readiness_status': ready['status'], 'route': selected['route'],
             'candidate_sha256': hashlib.sha256(HELPER.read_bytes()).hexdigest()}
    if own['role'] == 'target':
        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, code, value):
                raw = json.dumps(value).encode()
                self.send_response(code)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.client_address[0] != peer_ip or self.path != '/ready':
                    self.reply(403, {'error': 'unexpected peer or path'})
                    return
                self.reply(200, local)

            def do_POST(self):
                try:
                    if self.client_address[0] != peer_ip or self.path != '/finish':
                        raise ValueError('unexpected peer or path')
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 8192:
                        raise ValueError('body bound')
                    self.connection.settimeout(3)
                    value = json.loads(self.rfile.read(size))
                    check_remote(own, value)
                    self.reply(200, {'completed': True})
                    received.append(value)
                except (ValueError, KeyError, OSError):
                    self.reply(400, {'error': 'invalid completion'})

        server = HTTPServer((private_ip(selected['self']['TailscaleIPs']), 8765), Handler)
        server.timeout = 1
        deadline = time.monotonic() + 90
        try:
            while not received and time.monotonic() < deadline:
                server.handle_request()
            if not received:
                raise TimeoutError('peer did not finish bounded readiness exchange')
            return received[0]
        finally:
            server.server_close()
    opener = build_opener(ProxyHandler({}))
    base = f'http://{peer_ip}:8765'
    deadline = time.monotonic() + 90
    while True:
        try:
            with opener.open(base + '/ready', timeout=3) as response:
                remote = json.load(response)
            break
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)
    check_remote(own, remote)
    request = Request(base + '/finish', data=json.dumps(local).encode(),
                      headers={'Content-Type': 'application/json'})
    with opener.open(request, timeout=5) as response:
        if json.load(response) != {'completed': True}:
            raise ValueError('target did not acknowledge readiness')
    return remote


def run(role):
    identity = verify_permission()
    for key in ('ACTIONS_ID_TOKEN_REQUEST_URL', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'GH_TOKEN', 'GITHUB_TOKEN'):
        os.environ.pop(key, None)
    run_id = os.environ['GITHUB_RUN_ID'] + '0'
    own = manifest(role, run_id, '1', os.environ['GITHUB_SHA'])
    peer = node_name(run_id, '1', 'observer' if role == 'target' else 'target')
    report = {'version': 'route-readiness-live-v1', 'identity': identity, 'local': own,
              'candidate_sha256': hashlib.sha256(HELPER.read_bytes()).hexdigest(),
              'status': 'started', 'stage': 'passive-peer-discovery', 'readiness': {}}
    OUTPUT.parent.mkdir(exist_ok=True)
    try:
        # Discovery only: this path performs status reads, never ping or HTTP.
        report['initial_network'] = network_state(own['overlay_name'], peer, timeout=120)
        report['stage'] = 'candidate-readiness-before-any-http'
        selected = candidate.await_direct(own['overlay_name'], peer, timeout=30, record=report['readiness'])
        report['final_readiness_network'] = selected
        report['stage'] = 'post-readiness-identity-exchange'
        report['remote'] = exchange(own, selected, report['readiness'])
        report.update(status='passed', stage='complete')
    except Exception as error:
        # No authentication output or full environment enters diagnostics.
        message = str(error)[:500]
        message = re.sub(r'(?:tskey-[\w-]+|gh[pousr]_[\w]+|github_pat_[\w]+)', '[redacted]', message)
        report.update(status='failed', error_type=type(error).__name__, error=message)
        raise
    finally:
        OUTPUT.write_text(json.dumps(report, indent=2) + '\n')


def emit(role):
    # Explicit allowlist; no arbitrary directory bundling or public release upload.
    paths = ('readiness-validation.json', 'registration-auth-key.json',
             'network-registration.json', 'network-cleanup.json')
    files = {}
    for name in paths:
        path = ROOT / 'ci-artifacts' / name
        if path.exists():
            raw = path.read_bytes()
            if len(raw) > 131072:
                raise ValueError('diagnostic size bound')
            files[name] = {'sha256': hashlib.sha256(raw).hexdigest(), 'value': json.loads(raw)}
    value = {'version': 'route-readiness-log-envelope-v1', 'run_id': os.environ['GITHUB_RUN_ID'],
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
        print(json.dumps(verify_permission()))
    elif args.action == 'run':
        run(args.role)
    else:
        emit(args.role)


if __name__ == '__main__':
    main()
