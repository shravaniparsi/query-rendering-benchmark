"""Bounded active peer readiness outside all benchmark acquisition windows."""
import json
import subprocess
import time

from scripts.offhost_connectivity import private_ip, select_nodes


class RouteReadinessError(ValueError):
    pass


def await_direct(own_name, peer_name, *, timeout=30, record=None):
    """Require the original direct-route rule; do not accept relay-only pongs.

    Status observation alone does not initiate NAT traversal. At most three
    one-ping discovery attempts share the existing overall readiness budget.
    The exact same-run peer identity is validated before any ping is sent.
    """
    if not 0 < timeout <= 30:
        raise ValueError('readiness budget must be within thirty seconds')
    if record is None:
        record = {}
    started = time.monotonic()
    deadline = started + timeout
    record.update(version='direct-route-readiness-candidate-v1', status='started',
                  role='engineering readiness, outside acquisition windows',
                  timeout_s=timeout, own_name=own_name, peer_name=peer_name,
                  samples=[], probes=[])
    last_error = 'no valid direct-route observation'
    try:
        while time.monotonic() < deadline:
            selected = None
            try:
                remaining = deadline - time.monotonic()
                result = subprocess.run(['tailscale', 'status', '--json'], check=True,
                                        capture_output=True, text=True, timeout=min(5, remaining))
                selected = select_nodes(json.loads(result.stdout), own_name, peer_name)
                record['samples'].append({'elapsed_s': time.monotonic() - started, 'network': selected})
                if selected['route'] == 'direct':
                    record['status'] = 'passed'
                    return selected
                last_error = 'direct route not established'
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                last_error = str(error)[:300]
                record['samples'].append({'elapsed_s': time.monotonic() - started,
                                          'error_type': type(error).__name__, 'error': last_error})
            remaining = deadline - time.monotonic()
            if selected is not None and len(record['probes']) < 3 and remaining > 0:
                peer_ip = private_ip(selected['peer']['TailscaleIPs'])
                probe = {'peer_ip': peer_ip, 'elapsed_s': time.monotonic() - started}
                record['probes'].append(probe)
                try:
                    result = subprocess.run(['tailscale', 'ping', '--c', '1', '--timeout', '2s',
                                             '--until-direct=true', peer_ip],
                                            check=False, capture_output=True, text=True,
                                            timeout=min(3, remaining))
                    probe.update(returncode=result.returncode, stdout=result.stdout[:1000],
                                 stderr=result.stderr[:1000])
                except (OSError, subprocess.SubprocessError) as error:
                    probe.update(error_type=type(error).__name__, error=str(error)[:300])
                # A ping exit code is never accepted as route evidence. Re-read
                # the validated peer status, including after the final probe.
                continue
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(1, remaining))
        raise RouteReadinessError('direct route readiness failed: ' + last_error)
    except Exception:
        record['status'] = 'failed'
        raise
    finally:
        record['elapsed_s'] = time.monotonic() - started
