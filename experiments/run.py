"""Run one experiment end to end: start Ryu, build Mininet, start servers + clients,
inject the scenario event, collect CSVs.

  sudo python3 experiments/run.py --scenario E4 --mode adaptive [--threads 4] [--duration 30]

Scenarios (clients h1-h3 always generate the load; h4 is the "disturbance"):
  E1 balanced          3 equal servers
  E2 unequal servers   srv3 is a smaller machine: 2 workers instead of 8, 2x slower
  E3 hot server        at t=D/3, h4 hammers srv1 directly (bypassing the LB) with slow requests
  E4 server failure    at t=D/3, srv2 process is killed
  E5 link congestion   at t=D/3, srv1 floods link A with 9 Mbit/s UDP iperf toward h4,
                       the direction the responses travel (each direction has its own 10 Mbit/s)
  E6 scale-up          E1 with --threads 1/2/4/8 (run_all.sh loops it)
Output: results/<scenario>_<mode>_t<threads>/{h1,h2,h3}.csv, controller.csv, meta.json
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'topo'))
from mininet.log import setLogLevel

from topo import build

ap = argparse.ArgumentParser()
ap.add_argument('--scenario', default='E1', choices=['E1', 'E2', 'E3', 'E4', 'E5', 'E6'])
ap.add_argument('--mode', default='adaptive', choices=['static', 'adaptive'])
ap.add_argument('--threads', type=int, default=4, help='threads per client host')
ap.add_argument('--duration', type=float, default=30)
ap.add_argument('--out', default=os.path.join(ROOT, 'results'))
ap.add_argument('--user-dp', action='store_true', help='userspace OVS datapath (no kernel module)')
args = ap.parse_args()

PY = sys.executable
APP = os.path.join(ROOT, 'app')
out = os.path.join(args.out, f'{args.scenario}_{args.mode}_t{args.threads}')
os.makedirs(out, exist_ok=True)

CTRL_CSV = os.path.join(out, 'controller.csv')


def wait_for(cond, what, timeout=20):
    """Poll instead of sleeping a fixed time: fast on a fast VM, still correct on a slow one."""
    end = time.time() + timeout
    while not cond():
        if time.time() > end:
            sys.exit(f'timed out after {timeout} s waiting for {what}; see {out}/ryu.log')
        time.sleep(0.2)


def give_back(path):
    """Under sudo, hand the results back to the user who ran sudo, so they can edit or delete them."""
    uid, gid = os.environ.get('SUDO_UID'), os.environ.get('SUDO_GID')
    if os.geteuid() != 0 or not uid or not gid:
        return
    for d, _, files in os.walk(path):
        for p in [d] + [os.path.join(d, f) for f in files]:
            os.chown(p, int(uid), int(gid))


def ryu_listening():
    return bool(subprocess.run(['ss', '-ltnH', 'sport = :6653'], capture_output=True, text=True,
                               check=False).stdout.strip())


def all_servers_healthy():
    try:
        with open(CTRL_CSV, newline='') as f:
            return {r['server'] for r in csv.DictReader(f) if r['event'] == 'healthy'} >= {'srv1', 'srv2', 'srv3'}
    except (OSError, KeyError):
        return False


setLogLevel('warning')
ryu = subprocess.Popen([os.environ.get('RYU', 'ryu-manager'), os.path.join(ROOT, 'controller', 'lb_controller.py')],
                       env={**os.environ, 'LB_MODE': args.mode, 'LB_LOG': CTRL_CSV},
                       stdout=open(os.path.join(out, 'ryu.log'), 'w'),  # noqa: SIM115 (Ryu owns it until exit)
                       stderr=subprocess.STDOUT)
try:
    wait_for(ryu_listening, 'the Ryu controller to listen on port 6653')
except SystemExit:
    ryu.kill()
    raise
net = build(args.user_dp)
procs, servers = [], {}
try:
    net.start()
    net.waitConnected(timeout=15)
    for n in ('srv1', 'srv2', 'srv3'):
        weak = args.scenario == 'E2' and n == 'srv3'   # smaller machine: 2 workers, 2x slower
        servers[n] = net[n].popen([PY, os.path.join(APP, 'server.py'), '--name', n,
                                   '--workers', '2' if weak else '8', '--slow', '2.0' if weak else '1.0'])
    if args.scenario == 'E5':
        procs.append(net['h4'].popen(['iperf', '-s', '-u']))
    wait_for(all_servers_healthy, 'load reports from srv1, srv2 and srv3')

    clients = [net[h].popen([PY, os.path.join(APP, 'client.py'), '--name', h, '--threads', str(args.threads),
                             '--duration', str(args.duration), '--out', os.path.join(out, f'{h}.csv')])
               for h in ('h1', 'h2', 'h3')]
    time.sleep(args.duration / 3)
    event_ts = time.time()
    rest = str(int(args.duration * 2 / 3))
    if args.scenario == 'E3':
        procs.append(net['h4'].popen([PY, os.path.join(APP, 'client.py'), '--name', 'h4', '--vip', '10.0.0.11',
                                      '--threads', '12', '--work', '500', '--duration', rest,
                                      '--out', os.path.join(out, 'h4_direct.csv')]))
    elif args.scenario == 'E4':
        servers['srv2'].kill()
    elif args.scenario == 'E5':
        procs.append(net['srv1'].popen(['iperf', '-c', '10.0.0.4', '-u', '-b', '9M', '-t', rest]))
    else:
        event_ts = None
    for c in clients:
        c.wait()
    with open(os.path.join(out, 'meta.json'), 'w') as f:
        json.dump({'scenario': args.scenario, 'mode': args.mode, 'threads': args.threads,
                   'duration': args.duration, 'event_ts': event_ts}, f)
    print('done ->', out)
finally:
    for p in procs + list(servers.values()):
        p.kill()
    net.stop()
    ryu.terminate()
    ryu.wait()
    give_back(args.out)
