"""Native ARM PostgreSQL setup, containment and rolled-back SQL smoke only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiments.study_design.decision import require
from experiments.study_design.public_github import GitHub

REPOSITORY = 'shravaniparsi/query-rendering-benchmark'
WORKFLOW = REPOSITORY + '/.github/workflows/public-arm-database.yml@refs/heads/main'
INDEX_DIGEST = 'sha256:41fc5342eefba6cc2ccda736aaf034bbbb7c3df0fdb81516eba1ba33f360162c'
IMAGE_REFERENCE = 'postgres:18.0@' + INDEX_DIGEST
ARM_MANIFEST_DIGEST = 'sha256:5d1822a7565aecbf17323dd54754ab8b832963e62b9512f465c2f155db9262dd'
FILES = ('arm-database-permission.json', 'arm-database-preflight.json')
MARKER = 'QRL_ARM_DATABASE_EVIDENCE '


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def context(api, env):
    source = env.get('GITHUB_SHA', '')
    require(api.repository == REPOSITORY and env.get('GITHUB_REPOSITORY') == REPOSITORY,
            'dedicated public repository required')
    require(re.fullmatch('[0-9a-f]{40}', source) and source == env.get('QRL_ARM_DATABASE_SHA'),
            'separately recorded exact ARM database source required')
    require(env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and env.get('GITHUB_REF') == 'refs/heads/main'
            and env.get('GITHUB_WORKFLOW_REF') == WORKFLOW, 'manual main-branch database workflow required')
    require(env.get('GITHUB_ACTIONS') == 'true' and env.get('RUNNER_OS') == 'Linux'
            and env.get('RUNNER_ARCH') == 'ARM64', 'Linux ARM64 runner required')
    require(env.get('GITHUB_RUN_ID', '').isdigit() and env.get('GITHUB_RUN_ATTEMPT') == '1',
            'new first-attempt database preflight required')
    require(env.get('QRL_MAIN_ENABLED') == 'false' and env.get('QRL_QUALIFICATION_ENABLED') == 'false',
            'both study gates must remain explicitly false')
    require(api.require_public()['id'] == 1447601875, 'public repository identity differs')
    return {'version': 'arm-database-permission-v1', 'repository': REPOSITORY, 'source_commit': source,
            'run_id': env['GITHUB_RUN_ID'], 'run_attempt': '1', 'runner_arch': 'ARM64',
            'purpose': 'native PostgreSQL setup and untimed rolled-back transaction smoke only',
            'application_started': False, 'browser_started': False, 'network_nodes': 0,
            'qualification': False, 'study_acquisition': False, 'additional_spending_limit': 0}


def command(args):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=True, timeout=20).stdout


def write(name, value):
    output = ROOT / 'ci-artifacts'
    output.mkdir(exist_ok=True)
    (output / name).write_text(json.dumps(value, indent=2) + '\n')


def verify():
    identity = context(GitHub(os.environ['GITHUB_REPOSITORY'], os.environ['GH_TOKEN']), os.environ)
    require(platform.system() == 'Linux' and platform.machine() in ('aarch64', 'arm64')
            and platform.python_version() == '3.12.15', 'actual pinned Linux ARM64 Python required')
    require(command(['git', 'rev-parse', 'HEAD']).strip() == identity['source_commit'], 'checkout differs from dispatch source')
    require(not command(['git', 'status', '--porcelain', '--untracked-files=no']), 'tracked preflight source changed')
    write('arm-database-permission.json', identity)
    print(json.dumps(identity))


def checked_permission():
    value = json.loads((ROOT / 'ci-artifacts/arm-database-permission.json').read_bytes())
    require(value['version'] == 'arm-database-permission-v1' and value['source_commit'] == os.environ['GITHUB_SHA']
            == os.environ['QRL_ARM_DATABASE_SHA'] and value['run_id'] == os.environ['GITHUB_RUN_ID']
            and value['run_attempt'] == os.environ['GITHUB_RUN_ATTEMPT'] == '1', 'verified database identity differs')
    require(os.environ.get('QRL_MAIN_ENABLED') == 'false' and os.environ.get('QRL_QUALIFICATION_ENABLED') == 'false',
            'both study gates must remain explicitly false')
    return value


def inspect_container(container):
    require(re.fullmatch('[0-9a-f]{12,64}', container), 'exact disposable container ID required')
    value = json.loads(command(['docker', 'inspect', '--format', '{{json .}}', container]))
    require(value['Id'] == container and value['Config']['Image'] == IMAGE_REFERENCE
            and value['State']['Running'] is True and value['State']['Status'] == 'running'
            and type(value['State']['Pid']) is int and value['State']['Pid'] > 0,
            'running pinned PostgreSQL service identity required')
    return {'id': value['Id'], 'configured_reference': value['Config']['Image'], 'image_id': value['Image'],
            'pid': value['State']['Pid'], 'running': value['State']['Running'],
            'cpuset_cpus': value['HostConfig']['CpusetCpus']}


def validate_image(value, container_image_id):
    require(value['Id'] == container_image_id and value['Architecture'] == 'arm64' and value['Os'] == 'linux',
            'native Linux ARM64 image required')
    require(any(item in ('postgres@' + INDEX_DIGEST, 'docker.io/library/postgres@' + INDEX_DIGEST)
                for item in value.get('RepoDigests', [])), 'observed image must retain the frozen PostgreSQL index digest')
    return {'image_config_digest': value['Id'], 'architecture': value['Architecture'], 'os': value['Os'],
            'repo_digests': value['RepoDigests'], 'verified_index_digest': INDEX_DIGEST,
            'expected_arm_manifest_digest': ARM_MANIFEST_DIGEST,
            'manifest_basis': 'Official index metadata maps this immutable index to the ARM64 manifest; Docker image ID is a separate configuration digest.'}


def validate_settings(value):
    require(value['server_version_num'] == '180000' and value['version'].startswith('PostgreSQL 18.0 ')
            and re.search(r' on (?:aarch64|arm64)-', value['version']), 'native ARM PostgreSQL 18.0 required')
    require(all(value[name] == 'on' for name in ('fsync', 'full_page_writes', 'synchronous_commit')),
            'study durability settings must all remain on')


def validate_budget(value, pid, cpu):
    require(value['status'] == 'passed' and value['tasks'], 'live PostgreSQL process budget missing')
    roots = [row['identity'] for row in value['processes'].values() if row['identity']['pid'] == pid]
    require(len(roots) == 1 and roots[0]['name'] == 'postgres', 'exact PostgreSQL root missing from process sample')
    require(all(row['matches'] is True and row['allowed_cpus'] == row['expected_cpus'] == [cpu]
                for row in value['tasks']), 'PostgreSQL thread CPU binding differs')
    return roots[0]


def smoke(connection):
    with connection.cursor() as cursor:
        cursor.execute('SELECT 1')
        require(cursor.fetchone() == (1,), 'basic PostgreSQL SELECT failed')
        cursor.execute("SELECT version(), current_setting('server_version_num'), current_setting('fsync'), "
                       "current_setting('full_page_writes'), current_setting('synchronous_commit')")
        settings = dict(zip(('version', 'server_version_num', 'fsync', 'full_page_writes', 'synchronous_commit'), cursor.fetchone()))
        validate_settings(settings)
        cursor.execute('BEGIN')
        try:
            cursor.execute('CREATE TEMP TABLE qrl_arm_smoke (id integer PRIMARY KEY, value text NOT NULL) ON COMMIT DROP')
            cursor.execute("INSERT INTO qrl_arm_smoke VALUES (1, 'native-arm')")
            cursor.execute('SELECT id, value FROM qrl_arm_smoke')
            require(cursor.fetchall() == [(1, 'native-arm')], 'untimed transaction result differs')
        finally:
            cursor.execute('ROLLBACK')
        cursor.execute("SELECT to_regclass('pg_temp.qrl_arm_smoke') IS NULL")
        require(cursor.fetchone() == (True,), 'temporary smoke transaction did not roll back')
    return settings, {'select_one': True, 'temporary_transaction_verified': True, 'rolled_back': True,
                      'temporary_relation_absent': True, 'study_workload_started': False,
                      'comparative_performance_acquired': False}


def run():
    identity = checked_permission()
    for name in ('GH_TOKEN', 'GITHUB_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_URL', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN'):
        os.environ.pop(name, None)
    report = {'version': 'arm-database-preflight-v1', 'identity': identity, 'status': 'started',
              'stage': 'native-image', 'host': {'python': sys.version, 'platform': platform.platform(),
                                             'machine': platform.machine()}, 'study_acquisition': False,
              'budget_scope': 'Untimed setup containment snapshots, not performance outcomes'}
    try:
        import psycopg
        from experiments.issue_dashboard.cpu_budget import bind_external_tree, tree
        container = os.environ['QRL_POSTGRES_CONTAINER']
        initial = inspect_container(container); report['container_before'] = initial
        image = json.loads(command(['docker', 'image', 'inspect', '--format', '{{json .}}', initial['image_id']]))
        report['image'] = validate_image(image, initial['image_id'])
        cpus = sorted(os.sched_getaffinity(0)); require(len(cpus) >= 4, 'full standard host CPU inventory required')
        cpu = cpus[1]; report['host'].update(allowed_cpus=cpus, database_cpu=cpu)
        report['stage'] = 'one-core-binding'
        command(['docker', 'update', '--cpuset-cpus', str(cpu), container])
        bind_external_tree(initial['pid'], [cpu])
        assigned = inspect_container(container); report['container_assigned'] = assigned
        require(assigned['pid'] == initial['pid'] and assigned['image_id'] == initial['image_id']
                and assigned['cpuset_cpus'] == str(cpu), 'Docker database binding or identity differs')
        report['stage'] = 'untimed-transaction'
        with psycopg.connect(os.environ['QRL_TEST_DATABASE_URL'], connect_timeout=10, autocommit=True) as connection:
            report['budget_before'] = tree(initial['pid'], [cpu])
            before = validate_budget(report['budget_before'], initial['pid'], cpu)
            report['postgres_settings'], report['smoke'] = smoke(connection)
            report['budget_after'] = tree(initial['pid'], [cpu])
            after = validate_budget(report['budget_after'], initial['pid'], cpu)
            require(before == after, 'PostgreSQL root identity changed during setup check')
        report['container_after'] = inspect_container(container)
        require(report['container_after'] == assigned, 'PostgreSQL container identity or binding changed')
        report.update(status='passed', stage='complete', server_connection_closed=True)
    except Exception as error:
        report.update(status='failed', error_type=type(error).__name__, error=str(error)[:500])
        raise
    finally:
        write('arm-database-preflight.json', report)


def emit():
    files = {}
    for name in FILES:
        path = ROOT / 'ci-artifacts' / name
        if path.exists():
            require(not path.is_symlink(), 'symlink evidence refused')
            raw = path.read_bytes(); require(0 < len(raw) <= 262144, 'database evidence size bound')
            files[name] = {'sha256': sha(raw), 'value': json.loads(raw)}
    value = {'version': 'arm-database-log-envelope-v1', 'run_id': os.environ['GITHUB_RUN_ID'],
             'source_commit': os.environ['GITHUB_SHA'], 'files': files}
    text = json.dumps(value, separators=(',', ':'))
    require(not re.search(r'tskey-(?:auth|api|client)-|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}', text),
            'credential-shaped database evidence refused')
    print(MARKER + text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('verify', 'run', 'emit'))
    args = parser.parse_args()
    {'verify': verify, 'run': run, 'emit': emit}[args.action]()


if __name__ == '__main__':
    main()
