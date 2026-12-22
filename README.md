# SDN Adaptive Load Balancer

[![tests](https://github.com/leshawnlewispy/SDN-Adaptive-Load-Balancer/actions/workflows/tests.yml/badge.svg)](https://github.com/leshawnlewispy/SDN-Adaptive-Load-Balancer/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.8%2B-blue)
![OpenFlow 1.3](https://img.shields.io/badge/OpenFlow-1.3-orange)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A load balancer built into the network itself. A Ryu SDN controller places every new TCP connection on the
best server behind one virtual IP. It decides using live load reports from the servers and live traffic on
each network link, then installs OpenFlow rules so the switch carries the rest of the connection on its own.

**Results against round-robin**, on a Mininet network (30 s runs, 12 client threads):

- **Server crash:** failed requests **21.4 % → 3.3 %**. Errors stop **3.7 s** after the crash instead of lasting
  the rest of the run, because the dead server is detected and its flows deleted
- **Hot server:** p95 latency after the event **649 ms → 120 ms** (5.4× lower)
- **Unequal servers:** throughput **30.5 → 69.2 req/s** (2.3× higher), p95 latency **895 ms → 220 ms**
- **Congested link:** throughput **55.5 → 60.9 req/s** (10 % higher, average of three runs), because new connections move
  to the free path
- **Balanced load:** the same throughput and latency as round-robin at 12 client threads, and about 2 % less throughput
  at 24

**[Live demo →](https://leshawnlewispy.github.io/SDN-Adaptive-Load-Balancer/)** the dashboard with these recorded
results, no install needed.

![Server crash on the dashboard: round-robin keeps failing, adaptive recovers](docs/failover.gif)

## The problem

Round-robin balancing is blind. It keeps sending a third of the traffic to a server that is overloaded,
weaker than the others, or already dead, and it can't see a congested network path at all. This project moves
the decision into the network: the controller sees both how busy each server is and how busy the path to
it is, and picks per connection.

## How it works

```mermaid
flowchart LR
    subgraph Clients
        h1
        h2
        h3
        h4
    end
    h1 & h2 & h3 & h4 --- s1["s1 (edge)"]
    s1 -- "link A · 10 Mbit/s" --- s2
    s1 -- "link B · 10 Mbit/s" --- s3
    s2 --- srv1["srv1 10.0.0.11"] & srv2["srv2 10.0.0.12"]
    s3 --- srv3["srv3 10.0.0.13"]
    ryu(["Ryu controller"]) -.-|"OpenFlow 1.3"| s1 & s2 & s3
```

srv1 and srv2 share link A on purpose. That makes *server busy* and *path busy* two different signals, and the
controller has to weigh both.

```mermaid
sequenceDiagram
    participant C as Client
    participant S1 as Switch s1
    participant R as Ryu controller
    participant V as Chosen server
    V-)S1: UDP load report every 0.25 s (to 10.0.0.254, sent up to Ryu)
    S1-)R: report → server state updated
    C->>S1: TCP SYN to 10.0.0.100:8080
    S1->>R: no rule yet → PacketIn
    R->>R: score every healthy server, lowest wins
    R->>S1: FlowMod ×2: rewrite VIP → server, and server → VIP
    S1->>V: SYN, now addressed to the server
    V-->>C: reply, rewritten to come from 10.0.0.100
    Note over C,V: the rest of the connection never touches the controller
```

**Scoring.** For each new connection the lowest score wins:

```
score = 0.5 × estimated_connections / capacity  +  0.2 × cpu  +  0.3 × link_utilisation
```

| Mechanism | Why it's there |
|---|---|
| `estimated_connections` = last report + flows assigned since − flows the server finished since | Reports arrive every 0.25 s; without this, every new flow between two reports would pile onto the same server |
| Draining at 90 % of capacity, back at 70 % | Hysteresis, so a server near its limit doesn't flap in and out |
| Down after 3 s without a report; its flows are deleted by cookie | Clients reconnect to a live server instead of timing out |
| Link utilisation from switch port counters, per direction | A full-duplex link has 10 Mbit/s each way, so the busier direction is the bottleneck |
| A report counts only if it enters at that server's own switch port | Any host could send "srv1: idle" and pull all traffic onto srv1; it can fake a name or an IP, but not the port it's plugged into |
| Connection table for packets that beat their flow rule | Only a fresh SYN gets a new decision, so a connection never switches server mid-stream |
| Decision logic in pure Python (`controller/balancer.py`) | Tested with a fake clock, without Ryu or Mininet |

**Why these weights.** Connection load is the most direct measure of queueing, so it counts most. Link load is
next: on this topology one busy link slows two of the three servers. CPU counts least, because in Mininet all
hosts share one kernel and CPU, which makes it the noisiest signal. The weights were chosen by this reasoning
rather than tuned, and a sensitivity sweep is on the list below.

## Experiments

Every scenario runs twice, once with round-robin (the baseline) and once adaptive. Three client hosts with
4 threads each run for 30 s, and the event happens one third of the way in.

| # | Scenario | Event |
|---|---|---|
| E1 | Balanced | none (checks the adaptive logic costs nothing) |
| E2 | Unequal servers | srv3 has 2 workers instead of 8 and runs 2× slower |
| E3 | Hot server | h4 sends slow requests straight to srv1, bypassing the balancer |
| E4 | Server crash | the srv2 process is killed |
| E5 | Link congestion | srv1 sends 9 Mbit/s of UDP to h4 across link A, the direction responses travel |
| E6 | Scale-up | E1 with 1, 2, 4 and 8 threads per client host |

Measured: throughput, mean and p95 latency, p95 after the event, error rate, each server's share, Jain's
fairness of server utilisation, and (E4) how long errors last after the crash.

## Results

One run per scenario and mode (three for E5), on a 4-core Ubuntu VM.

| Scenario | Metric | Round-robin | Adaptive |
|---|---|---|---|
| E1 balanced | throughput · p95 latency | 75.9 req/s · 115 ms | 77.1 req/s · 114 ms |
| E2 unequal servers | throughput · p95 latency | 30.5 req/s · 895 ms | **69.2 req/s · 220 ms** |
| E3 hot server | p95 after the event | 649 ms | **120 ms** |
| E4 server crash | failed requests · error window | 21.4 % · 20 s (until the end) | **3.3 % · 3.7 s** |
| E5 link congestion | throughput · p95 after the event | 55.3 req/s · 309 ms | **61.8 req/s** · 294 ms |
| E6 24 client threads | throughput · p95 latency | 146 req/s · 126 ms | 143 req/s · 136 ms |

**What link awareness is worth (E5).** srv1 and srv2 share link A. When it fills up, round-robin keeps sending them two
thirds of the requests and every client slows down. Adaptive sees the traffic on the link and moves requests to srv3 on
link B (its share goes from 33 % to 49 %). While the link is congested, throughput is 53.9 req/s instead of 43.9. E5 was
run three times: over the whole run, round-robin got 55.3, 55.7 and 55.6 req/s and adaptive 61.8, 59.1 and 61.9. The p95
latency hardly improves (one of the three runs was slightly worse), because requests that still cross link A are slow in
both modes. The table and graphs show the first run.

**Where it doesn't win.** At 24 client threads with nothing wrong (E6), adaptive gets about 2 % less throughput and 8 %
higher p95 latency than round-robin: when the servers are equal, perfect rotation is already optimal and adaptive's
choices add a little noise.

![Latency](results/latency.png)
![E3: hot server over time](results/e3_timeline.png)
![E4: server crash over time](results/e4_timeline.png)
![E5: congested link over time](results/e5_timeline.png)

Full numbers are in [`results/summary.md`](results/summary.md).

## Quick start

The tests need nothing but Python 3:

```bash
python3 tests/test_balancer.py    # decision logic, with a fake clock
python3 tests/test_socket.py      # real TCP server and client on localhost
python3 tests/test_dashboard.py   # the dashboard only accepts requests from its own page
```

The network needs Ubuntu with Mininet and Open vSwitch (the Mininet VM works). Ryu 4.34 needs Python 3.8 or 3.9:

```bash
sudo apt install mininet openvswitch-switch iperf
python3.9 -m venv ~/ryu && ~/ryu/bin/pip install "setuptools<58" wheel
~/ryu/bin/pip install -r requirements-controller.txt
export RYU=~/ryu/bin/ryu-manager
pip3 install -r requirements.txt   # for the graphs
```

On Ubuntu 22.04 or newer, get a 3.9 interpreter with `uv python install 3.9` or the deadsnakes PPA.

**Run everything** (about 15 minutes, results and graphs go to `results/`):

```bash
sudo env RYU=$RYU ./experiments/run_all.sh
sudo env RYU=$RYU python3 experiments/run.py --scenario E4 --mode adaptive   # or a single run
```

**Dashboard** (run any experiment from the browser and watch the results come in):

```bash
sudo env RYU=$RYU python3 dashboard/server.py   # then open http://localhost:8000
```

The dashboard listens on 127.0.0.1 only and accepts requests only from its own page. It runs as root and its
buttons execute the experiment and test scripts from this folder, so run it on a single-user lab VM, not on a
shared machine where other users could edit those files.

![Dashboard: the server crash scenario](docs/dashboard.png)

**Live demo by hand** (two terminals):

```bash
LB_MODE=adaptive $RYU controller/lb_controller.py           # terminal 1

sudo python3 topo/topo.py                                   # terminal 2
mininet> srv1 python3 app/server.py --name srv1 &
mininet> srv2 python3 app/server.py --name srv2 &
mininet> srv3 python3 app/server.py --name srv3 --slow 3 &
mininet> h1 python3 app/client.py --name h1 --threads 4 --duration 20 --out /tmp/h1.csv
mininet> sh ovs-ofctl -O OpenFlow13 dump-flows s1            # the NAT rewrite rules
mininet> srv2 pkill -f "name srv2"                           # crash a server, watch terminal 1
```

Add `--user-dp` to the topology, experiment or dashboard commands if Open vSwitch has no kernel module
(for example in a container). If a run hangs, clean up with `sudo mn -c`.

## Project layout

```
app/          server.py (threaded TCP server + UDP load agent), client.py (load generator, CSV log)
controller/   balancer.py (decision logic), lb_controller.py (Ryu app: ARP, NAT flows, port stats)
topo/         topo.py (Mininet network)
experiments/  run.py (one run end to end), run_all.sh (all scenarios + analysis)
analysis/     analyze.py (summary tables and graphs)
dashboard/    server.py + index.html (local web UI, listens on 127.0.0.1 only)
tests/        unit, socket and dashboard tests (run in CI on every push)
```

## Limitations and next steps

- **The topology is hard-coded.** Server addresses and switch ports are constants in the controller. Next:
  learn them with LLDP topology discovery and let servers register through their first load report.
- **The weights are not tuned.** Next: a sweep over the three weights on E2, E3 and E5.
- **One run per scenario,** except E5. The large gaps (E2, E3, E4) are far outside run-to-run noise; the small ones
  (E1, E6) are not. Next: repeat each run five times and report the spread.
- **Quiet connections expire after 60 s.** The NAT rules are removed after 60 s without a packet, so a request that takes
  longer than that to answer fails. Next: TCP keepalives or a configurable timeout.
- **A server that drops off the network leaves open connections hanging** until the client times out. A killed process
  is handled quickly because its host still refuses connections. Next: have the controller send a TCP reset.
- **No protection against connection floods.** Every new connection costs a controller decision and two flow rules.
  Next: rate-limit new connections per client with OpenFlow meters.
- **Ryu is no longer maintained.** Next: move to os-ken, OpenStack's maintained fork.
- **CPU is a weak signal in Mininet,** since every host shares the same machine.
- **One edge switch makes the decisions.** More client-facing switches would need the connection table shared
  between them.
- **A single controller** is a single point of failure. Production SDN would run a controller cluster.

## License

[MIT](LICENSE)
