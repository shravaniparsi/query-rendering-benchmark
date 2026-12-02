"""Source-bound ARM exact-fit replay and software checks; never acquisition."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.study_design.decision import require
from experiments.study_design.public_github import GitHub

REPOSITORY = 'shravaniparsi/query-rendering-benchmark'
WORKFLOW = REPOSITORY + '/.github/workflows/public-arm-preflight.yml@refs/heads/main'
PINS = {
    'data/decision-artifact/development-v1-1/model.json': '6754de7d8f2cf01f4f575651d86f8f9edda50bd91e48fb6aa51b0f9c48f287cd',
    'data/endtoend-distribution/v1-1/training-inputs.json': '7d1e58aa4d1508de31acd711c759022286f9b30580fe8b2973c866688d3e5839',
}
FILES = ('arm-software-permission.json', 'arm-software-preflight.json',
         'actual-fit-replay.json', 'decision-contracts.json')
MARKER = 'QRL_ARM_SOFTWARE_EVIDENCE '


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def context(api, env):
    source = env.get('GITHUB_SHA', '')
    require(api.repository == REPOSITORY and env.get('GITHUB_REPOSITORY') == REPOSITORY,
            'dedicated public execution repository required')
    require(re.fullmatch('[0-9a-f]{40}', source) and source == env.get('QRL_ARM_PREFLIGHT_SHA'),
            'separately recorded exact ARM preflight source required')
    require(env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and env.get('GITHUB_REF') == 'refs/heads/main'
            and env.get('GITHUB_WORKFLOW_REF') == WORKFLOW, 'manual main-branch ARM workflow required')
    require(env.get('GITHUB_ACTIONS') == 'true' and env.get('RUNNER_OS') == 'Linux'
            and env.get('RUNNER_ARCH') == 'ARM64', 'standard Linux ARM64 runner required')
    require(env.get('GITHUB_RUN_ID', '').isdigit() and env.get('GITHUB_RUN_ATTEMPT') == '1',
            'new first-attempt software preflight required')
    require(env.get('QRL_MAIN_ENABLED') == 'false' and env.get('QRL_QUALIFICATION_ENABLED') == 'false',
            'both study gates must remain explicitly false')
    repository = api.require_public()
    require(repository['id'] == 1447601875, 'public repository identity differs')
    return {'version': 'arm-software-permission-v1', 'repository': REPOSITORY, 'source_commit': source,
            'run_id': env['GITHUB_RUN_ID'], 'run_attempt': '1', 'runner_arch': 'ARM64',
            'purpose': 'unchanged development-fit replay and synthetic software contracts only',
            'application_started': False, 'database_started': False, 'browser_started': False,
            'network_nodes': 0, 'qualification': False, 'study_acquisition': False, 'additional_spending_limit': 0}


def pinned_artifacts():
    result = {}
    for name, expected in PINS.items():
        actual = sha((ROOT / name).read_bytes())
        require(actual == expected, 'frozen model/training bytes differ: ' + name)
        result[name] = actual
    return result


def write(name, value):
    output = ROOT / 'ci-artifacts'
    output.mkdir(exist_ok=True)
    (output / name).write_text(json.dumps(value, indent=2) + '\n')


def verify():
    identity = context(GitHub(os.environ['GITHUB_REPOSITORY'], os.environ['GH_TOKEN']), os.environ)
    require(platform.system() == 'Linux' and platform.machine() in ('aarch64', 'arm64')
            and platform.python_version() == '3.12.15', 'actual pinned Linux ARM Python runtime required')
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True,
                          timeout=15, check=True).stdout.strip()
    require(head == identity['source_commit'], 'executing checkout differs from dispatch source')
    clean = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=ROOT,
                           capture_output=True, text=True, timeout=15, check=True).stdout
    require(not clean, 'tracked source changed before ARM preflight')
    identity['artifact_sha256'] = pinned_artifacts()
    write('arm-software-permission.json', identity)
    print(json.dumps(identity))


def checked_permission():
    value = json.loads((ROOT / 'ci-artifacts/arm-software-permission.json').read_bytes())
    require(value['version'] == 'arm-software-permission-v1' and value['source_commit'] == os.environ['GITHUB_SHA']
            == os.environ['QRL_ARM_PREFLIGHT_SHA'] and value['run_id'] == os.environ['GITHUB_RUN_ID']
            and value['run_attempt'] == os.environ['GITHUB_RUN_ATTEMPT'] == '1', 'verified preflight identity differs')
    require(os.environ.get('QRL_MAIN_ENABLED') == 'false' and os.environ.get('QRL_QUALIFICATION_ENABLED') == 'false',
            'both study gates must remain explicitly false')
    require(value['artifact_sha256'] == pinned_artifacts(), 'preflight artifact identity changed')
    return value


def bounded_command(args, timeout):
    started = time.monotonic()
    try:
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False)
        return {'status': 'completed', 'returncode': result.returncode, 'elapsed_s': time.monotonic() - started,
                'stdout': result.stdout[:16000], 'stderr': result.stderr[:16000],
                'stdout_sha256': sha(result.stdout.encode()), 'stderr_sha256': sha(result.stderr.encode()),
                'output_truncated': len(result.stdout) > 16000 or len(result.stderr) > 16000}
    except (OSError, subprocess.SubprocessError) as error:
        return {'status': 'failed', 'error_type': type(error).__name__, 'error': str(error)[:500],
                'elapsed_s': time.monotonic() - started}


def run():
    identity = checked_permission()
    for name in ('GH_TOKEN', 'GITHUB_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_URL', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN'):
        os.environ.pop(name, None)
    report = {'version': 'arm-software-preflight-v1', 'identity': identity, 'status': 'started',
              'stage': 'exact-development-fit', 'python': sys.version, 'platform': platform.platform(),
              'machine': platform.machine(), 'commands': {}, 'study_acquisition': False}
    try:
        result = bounded_command([sys.executable, 'scripts/check_experimental_fit.py', '--data',
                                  'data/endtoend-distribution/v1-1', '--fit', 'data/decision-artifact/development-v1-1',
                                  '--output', 'ci-artifacts/actual-fit-replay.json'], 300)
        report['commands']['exact_fit'] = result
        require(result.get('status') == 'completed' and result.get('returncode') == 0,
                'unchanged development model did not replay exactly on ARM')
        fit = json.loads((ROOT / 'ci-artifacts/actual-fit-replay.json').read_bytes())
        require(fit['status'] == 'passed' and fit['model_file_sha256'] == PINS['data/decision-artifact/development-v1-1/model.json']
                and fit['training_inputs_sha256'] == PINS['data/endtoend-distribution/v1-1/training-inputs.json'],
                'exact replay report does not bind unchanged inputs')
        report['stage'] = 'synthetic-decision-contracts'
        result = bounded_command([sys.executable, 'scripts/check_decision_contracts.py', '--output',
                                  'ci-artifacts/decision-contracts.json'], 180)
        report['commands']['decision_contracts'] = result
        require(result.get('status') == 'completed' and result.get('returncode') == 0,
                'synthetic decision contracts did not pass on ARM')
        contracts = json.loads((ROOT / 'ci-artifacts/decision-contracts.json').read_bytes())
        require(contracts['status'] == 'passed' and contracts['skipped'] == contracts['errors'] == contracts['failures'] == 0,
                'synthetic decision contracts incomplete')
        report['artifact_sha256_after'] = pinned_artifacts()
        report.update(status='passed', stage='complete')
    except Exception as error:
        report.update(status='failed', error_type=type(error).__name__, error=str(error)[:500])
        raise
    finally:
        write('arm-software-preflight.json', report)


def emit():
    files = {}
    for name in FILES:
        path = ROOT / 'ci-artifacts' / name
        if path.exists():
            require(not path.is_symlink(), 'symlink evidence refused')
            raw = path.read_bytes()
            require(0 < len(raw) <= 131072, 'software evidence size bound')
            files[name] = {'sha256': sha(raw), 'value': json.loads(raw)}
    value = {'version': 'arm-software-log-envelope-v1', 'run_id': os.environ['GITHUB_RUN_ID'],
             'source_commit': os.environ['GITHUB_SHA'], 'files': files}
    text = json.dumps(value, separators=(',', ':'))
    require(not re.search(r'tskey-(?:auth|api|client)-|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}', text),
            'credential-shaped software evidence refused')
    print(MARKER + text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('verify', 'run', 'emit'))
    args = parser.parse_args()
    {'verify': verify, 'run': run, 'emit': emit}[args.action]()


if __name__ == '__main__':
    main()
