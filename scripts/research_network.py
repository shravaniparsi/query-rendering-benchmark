"""OIDC-only research nodes with script-enforced own-node cleanup.

The provider's Devices Core Write scope is broader than this script: its tag
selector does not establish a tag boundary for device removal. Use only a
dedicated research tailnet after explicit approval of that scope.
"""
import argparse
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode,urlsplit
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from experiments.study_design.decision import require
from experiments.study_design.public_github import GitHub

VERSION='1.104.4'
BINARY_SHA='624ea093d47d62cf56f17b8332d74b8decda4a1faa610ebc60a1de334b2b3dc9'
CLIENT_DISTRIBUTIONS={
    'X64':('amd64',BINARY_SHA),
    'ARM64':('arm64','a1c249ce6bdebef62e1ae3b997595555bce2ae4709bf95a718e9ca7a129dad7e'),
}
TAG='tag:qrl-main-ci'


class NetworkAPIError(RuntimeError):
    def __init__(self,status):self.status=status;super().__init__('Research network API status '+str(status))


def request_json(url,*,headers=None,data=None,method=None):
    try:
        with urlopen(Request(url,headers=headers or {},data=data,method=method),timeout=60) as response:
            raw=response.read();return json.loads(raw) if raw else {}
    except HTTPError as error:raise NetworkAPIError(error.code) from None


def access_token():
    endpoint=os.environ['ACTIONS_ID_TOKEN_REQUEST_URL'];parsed=urlsplit(endpoint)
    require(parsed.scheme=='https' and parsed.hostname.endswith('.actions.githubusercontent.com'),'GitHub native workload-token endpoint required')
    endpoint+=('&' if parsed.query else '?')+urlencode({'audience':os.environ['QRL_TS_AUDIENCE']})
    token=request_json(endpoint,headers={'Authorization':'Bearer '+os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']})['value']
    return request_json('https://api.tailscale.com/api/v2/oauth/token-exchange',data=urlencode({'client_id':os.environ['QRL_TS_CLIENT_ID'],'jwt':token}).encode(),
        headers={'Content-Type':'application/x-www-form-urlencoded'})['access_token']


def api(path,*,method='GET',token):
    require(path.startswith(('device/','tailnet/-/devices')) and '..' not in path,'restricted device API path required')
    return request_json('https://api.tailscale.com/api/v2/'+path,method=method,headers={'Authorization':'Bearer '+token})


def auth_key_api(token,*,key_id=None,method='GET',value=None):
    require((method=='POST' and key_id is None) or (method in ('GET','DELETE') and isinstance(key_id,str) and re.fullmatch('[A-Za-z0-9]+',key_id)),
        'only create or inspect/revoke the exact issued auth key')
    path='tailnet/-/keys'+('/'+key_id if key_id is not None else '')
    return request_json('https://api.tailscale.com/api/v2/'+path,method=method,data=json.dumps(value).encode() if value is not None else None,
        headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})


def verify_key_receipt(receipt,name):
    create=receipt['capabilities']['devices']['create']
    require(receipt['description']==name and re.fullmatch('[A-Za-z0-9]+',receipt['key_id']) and create.get('ephemeral') is False and create.get('reusable') is False
        and create.get('preauthorized') is True and create.get('tags')==[TAG],'explicit single-use ordinary research key acknowledgement required')
    created=datetime.fromisoformat(receipt['created'].replace('Z','+00:00'));expires=datetime.fromisoformat(receipt['expires'].replace('Z','+00:00'))
    require(created.tzinfo is not None and expires.tzinfo is not None and 0<(expires-created).total_seconds()<=601,'research registration key must expire within ten minutes')
    return True


def hostname(task,role):
    require(task in ('inventory','analytics') and role in ('target','observer') and os.environ['GITHUB_RUN_ATTEMPT']=='1','fixed research role/first attempt required')
    return 'qrl-'+os.environ['GITHUB_RUN_ID']+('0' if task=='inventory' else '1')+'-1-'+role


def verify_own(device,node_id,name):
    require(device['nodeId']==node_id and device['hostname']==name and device['tags']==[TAG] and device.get('isExternal') is not True,
        'device is not this run\'s exclusively tagged research node')
    return True


def verify_standard(device,node_id,name,key_receipt=None):
    verify_own(device,node_id,name)
    if key_receipt is None:require(device.get('isEphemeral') is False,'provider did not explicitly confirm ordinary non-ephemeral registration')
    else:
        verify_key_receipt(key_receipt,name)
        require(device.get('isEphemeral') is not True,'device status contradicts the acknowledged non-ephemeral registration key')
    return True


def client_distribution(runner_arch):
    require(runner_arch in CLIENT_DISTRIBUTIONS,'supported research client architecture required')
    return CLIENT_DISTRIBUTIONS[runner_arch]


def install_client():
    architecture,checksum=client_distribution(os.environ.get('RUNNER_ARCH'))
    url=f'https://pkgs.tailscale.com/stable/tailscale_{VERSION}_{architecture}.tgz'
    with urlopen(url,timeout=60) as response:raw=response.read()
    require(hashlib.sha256(raw).hexdigest()==checksum,'official pinned client tarball checksum differs')
    with tempfile.TemporaryDirectory(prefix='qrl-tailscale-install-') as temp,tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as archive:
        for name in ('tailscale','tailscaled'):
            member=archive.getmember(f'tailscale_{VERSION}_{architecture}/{name}');require(member.isfile(),'official client binary missing')
            path=Path(temp)/name;path.write_bytes(archive.extractfile(member).read());subprocess.run(['sudo','-n','install','-m','0755',str(path),'/usr/local/bin/'+name],check=True,capture_output=True)
    return architecture,checksum


def register(output,name):
    token=access_token();listed=api('tailnet/-/devices?fields=all',token=token)['devices']
    allowed={f"qrl-{os.environ['GITHUB_RUN_ID']}{suffix}-1-{role}" for suffix in ('0','1') for role in ('target','observer')}-{name}
    require(len(listed)<4 and len({d.get('hostname') for d in listed})==len(listed)
        and all(d.get('hostname') in allowed and d.get('tags')==[TAG] and d.get('isEphemeral') is not True and d.get('isExternal') is not True for d in listed),
        'dedicated research network must contain only this run\'s other standard nodes; unrelated or previous nodes require attention')
    client_architecture,client_checksum=install_client();subprocess.run(['sudo','-n','install','-d','-m','0755','/var/run/tailscale'],check=True,capture_output=True)
    with Path('/tmp/qrl-tailscaled-private.log').open('w') as log:
        # Private daemon/auth output is never a public research artifact. Filtered
        # role/route records are retained by the measurement collector instead.
        subprocess.Popen(['sudo','-n','/usr/local/bin/tailscaled','--state=mem:','--socket=/var/run/tailscale/tailscaled.sock','--port=41641'],stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
    deadline=time.monotonic()+10
    while not Path('/var/run/tailscale/tailscaled.sock').exists():
        require(time.monotonic()<deadline,'research overlay socket did not become ready');time.sleep(.1)
    issued=auth_key_api(token,method='POST',value={'description':name,'expirySeconds':600,
        'capabilities':{'devices':{'create':{'reusable':False,'ephemeral':False,'preauthorized':True,'tags':[TAG]}}}})
    secret=issued.pop('key');receipt={'description':issued['description'],'key_id':issued['id'],'created':issued['created'],'expires':issued['expires'],'capabilities':issued['capabilities']}
    # Retain only non-secret provider acknowledgement. The disposable secret lives
    # in a private temporary file and is never a command argument or CI artifact.
    output.parent.mkdir(parents=True,exist_ok=True);output.with_name('registration-auth-key.json').write_text(json.dumps(receipt,indent=2)+'\n')
    try:
        verify_key_receipt(receipt,name);require(isinstance(secret,str) and secret.startswith('tskey-auth-') and 20<len(secret)<500,'issued one-time registration key required')
        with tempfile.NamedTemporaryFile(mode='w',prefix='qrl-private-registration-',suffix='.key') as key_file:
            key_file.write(secret);key_file.flush()
            command=['sudo','-n','/usr/local/bin/tailscale','up','--auth-key=file:'+key_file.name,'--advertise-tags='+TAG,
                '--hostname='+name,'--accept-routes=false','--accept-dns=false','--timeout=2m']
            result=subprocess.run(command,capture_output=True,timeout=150);require(result.returncode==0,'standard tagged research-node registration failed; no auth output exported')
    finally:
        secret=None
        try:auth_key_api(token,key_id=receipt['key_id'],method='DELETE')
        except NetworkAPIError as error:
            if error.status!=404:raise
    status=json.loads(subprocess.run(['tailscale','status','--json'],check=True,capture_output=True,text=True).stdout);node_id=status['Self']['ID']
    record={'hostname':name,'node_id':node_id,'tag':TAG,'registration_mode':'standard-tagged-v1','client_version':VERSION,'client_architecture':client_architecture,'client_tarball_sha256':client_checksum,'verified_standard_node':False}
    output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(record,indent=2)+'\n')
    device=api('device/'+node_id+'?fields=all',token=token)
    record['provider_fields']=sorted(device);record['provider_is_ephemeral']=device.get('isEphemeral');output.write_text(json.dumps(record,indent=2)+'\n')
    verify_standard(device,node_id,name,receipt);require(status['BackendState']=='Running' and status['TUN'] is True,'running kernel overlay required')
    record['ordinary_mode_confirmation']='explicit non-ephemeral, single-use auth-key acknowledgement issued through short-lived OIDC'
    record['registration_auth_key_id']=receipt['key_id']
    record['verified_standard_node']=True;output.write_text(json.dumps(record,indent=2)+'\n');print(json.dumps({'status':'registered','hostname':name,'tag':TAG,'ephemeral':False}))


def cleanup(output,name):
    if not output.exists():
        try:
            status=json.loads(subprocess.run(['tailscale','status','--json'],check=True,capture_output=True,text=True).stdout);node_id=status['Self']['ID']
            require(status['Self']['HostName']==name,'unrecorded overlay is not this run\'s research node')
        except (FileNotFoundError,subprocess.CalledProcessError,KeyError):
            print(json.dumps({'status':'no registered local research node'}));return
    else:
        record=json.loads(output.read_bytes());require(record['hostname']==name and record['tag']==TAG,'cleanup ownership record differs');node_id=record['node_id']
    require(re.fullmatch('[A-Za-z0-9]+',node_id),'bounded native node identity required');token=access_token()
    try:device=api('device/'+node_id+'?fields=all',token=token)
    except NetworkAPIError as error:
        if error.status!=404:raise
        device=None
    if device is not None:verify_own(device,node_id,name);api('device/'+node_id,method='DELETE',token=token)
    try:api('device/'+node_id+'?fields=all',token=token)
    except NetworkAPIError as error:require(error.status==404,'node deletion verification failed')
    else:raise ValueError('standard research node remains registered')
    try:subprocess.run(['sudo','-n','tailscale','logout'],capture_output=True,check=False,timeout=30)
    except FileNotFoundError:pass  # API-only recovery needs no local client installation.
    path=output.with_name('network-cleanup.json');path.write_text(json.dumps({'status':'removed','hostname':name,'node_id':node_id,'tag':TAG,'verified_absent':True},indent=2)+'\n');print(json.dumps({'status':'removed','hostname':name,'tag':TAG}))


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=('register','cleanup'));parser.add_argument('--task',required=True);parser.add_argument('--role',required=True);parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    require(os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_OS')=='Linux' and os.environ.get('RUNNER_ARCH') in CLIENT_DISTRIBUTIONS and os.environ.get('QRL_STANDARD_TAGGED_NETWORK_APPROVED')=='true','explicitly approved disposable Linux x64 or ARM64 research-network setup required')
    name=hostname(args.task,args.role)
    if args.action=='register':
        github=GitHub(os.environ['GITHUB_REPOSITORY'],os.environ.pop('QRL_GITHUB_READ_TOKEN'));github.require_public();require(github.repository=='shravaniparsi/query-rendering-benchmark','unexpected research repository');register(args.output,name)
    else:cleanup(args.output,name)


if __name__=='__main__':main()
