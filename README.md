# LEO-Sim

**English** | [简体中文](README.zh-CN.md)

**A single-machine, multi-fidelity simulator for LEO mega-constellation networks.**

Real-TLE topology and contact intervals (P1) → flow-level routing (P2, *K2*) → packet-level slices with CBR / TCP-SACK / QUIC / MPQUIC / DTN abstractions (P3, *K3*), plus a local web console.

> Research prototype — α–κ increments, December 2026. P1 16 tests · P2 10 tests · P3 38 tests (all green).

---

## New to LEO? Start with [`learn/`](learn/README.md)

If you are a student new to LEO satellite networks, begin with the Chinese learning section [`learn/`](learn/README.md). It explains every technical term in this repository from scratch, in the order the simulator uses them:

- **10 chapters** — Kepler orbits & Walker constellations · TLE & SGP4 · coordinates, time & visibility · laser ISLs & contact intervals · graphs & routing · OD traffic & the flow level (K2) · **what a K3 slice is** + transport protocols (CBR/TCP/QUIC/MPQUIC/DTN, CUBIC/BBR/HyStart, L4 replay) · statistics, censoring & reproducibility · hands-on labs · **how to plug in and test a new routing protocol**
- **11 labs** — runnable commands on P1/P2/P3 (TLE anatomy, Walker vs. TLE topology, contact censoring, hardware sensitivity, six routing protocols, a new `hop_count` protocol, slice sweeps, a 0.5 s outage on TCP/QUIC/DTN, bootstrap CIs, reading the L4-vs-K3 iota comparison, writing and testing your own routing protocol)
- **[Glossary](learn/术语表.md)** — ~170 Chinese–English terms with one-line definitions and chapter references
- Three reading routes: ~40 min overview · ~3 h entry (chapters 1–7 + labs 1/3/5) · ~1 week deep read

Key English terms are given in parentheses at first use, and the lab commands are language-independent. If anything is unclear or wrong, please open an issue.

---

## Why LEO-Sim

The literature is split between **flow-level / analytical design tools** that scale to tens of thousands of satellites but cannot see protocol dynamics, and **container/VM emulators** that run real stacks but stop at hundreds to ~1,000 satellites on one machine. LEO-Sim takes a third position: a **simulation-first "bridge"** built around three layers that share one time axis and one set of data.

- **Real, traceable constellations.** Frozen TLE snapshots (prefix 5,952 and complete active catalogue 10,532 satellites, SATCAT-filtered) via SGP4, plus Walker synthetic controls; Kepler + J2 propagation, TEME→ECEF.
- **Terminal-constrained laser ISL topology.** kNN candidates filtered by range, Earth clearance, tracking angular rate and per-satellite terminal budget, with acquisition/release times; ISL and ground-station contact intervals (right-censoring flagged).
- **Two fidelities on the same path.** A multi-epoch **flow-level** engine (fluid queues, six routing baselines, shared gateway capacity) and a **packet-level slice** that turns one OD path (plus an edge-disjoint backup path) into a queueing network driven by the flow-level load trace.
- **Transport abstractions with mechanism-level evidence.** CBR, TCP-SACK, QUIC (RFC 9002-style loss detection + PTO), MPQUIC (round-robin / min-RTT / redundant), DTN store-and-forward; pacing, RTO/PTO, byte-exact analytic consistency checks.
- **Contact/outage studies.** `LinkSpec.outages` windows can be driven directly by P1 TLE contact tables — 15–35 s contact gaps, periodic outages, post-gap `resume` — comparing TCP, QUIC, DTN and CBR.
- **ISTN-style transport metrics.** Every transport summary reports `transfer_efficiency` (= 1 − retransmission ratio), RTT percentiles (`rtt_ms_p50/p90/p95/p99`, with `rtt_ms_mean`, `rtt_min_ms`, `rtt_samples`) and `buffer_delay_pct` = 100·(mean RTT − min RTT)/min RTT — the key columns of the IETF BMWG ISTN transport benchmarking draft.
- **Reproducible and lightweight.** Deterministic engines, CSV/JSON outputs, resumable experiment drivers, a stdlib-only local web console and a full user manual. The packet-level layer has **no dependencies outside the Python standard library**.

---

## Repository layout

```
P1/        Orbit & topology kernel: TLE/SGP4, Walker, terminal-constrained ISL, contacts,
           CLI + HTTP query API + static dashboards + parametric link budget
                                                                   (leo_sim, 16 tests)
P2/        K2 flow-level engine: 6 routing baselines, fluid queues, failures,
           P2-beta (shared GS capacity, IPF traffic, CGR-lite) + ECMP / 15 s sub-epoch
                                                                   (leo_p2, 10 tests)
P3/        K3 packet-level slice engine + transport abstractions + experiments
           α (CBR) · β (TCP/QUIC/MPQUIC) · γ (outages/DTN/fairness) · δ (phase/params)
           · ε/ζ (P1 contact-gap driven outages, prefix & full TLE)
           · η (full-catalogue gap ensemble, bootstrap 95% CI) · θ (ISTN metrics, L4 replay generator)
           · ι (L4 replay executed on a root host vs K3; CUBIC/BBR cc abstractions)
           · κ (measurement calibration vs Starlink / WetLinks; operator-priority gaps)
                                                                    (leo_p3, 38 tests)
learn/     beginner guide (Chinese): 10 chapters, 11 labs, ~170-term glossary
P1/configs, P2/configs          scenario YAMLs (s0 smoke, s1 1.6k, s4 50k, s5 100k, s6 TLE …)
P3/scripts                      resumable experiment drivers (alpha … iota)
P3/leo_p3/webapp.py, webui.html local web console
P3/docs/, P2/docs/              stage reports and how-to guides (Chinese)
用户手册.md                       full system user manual (Chinese)
LEO仿真系统设计目标与用户需求_调研.md   design-goals / user-needs survey (Chinese, 20 sources)
README.md / README.zh-CN.md     English / Chinese README
Dockerfile, .dockerignore       optional container image (python:3.11-slim; tests run at build time)
```

---

## Quick start

Requirements: **Python ≥ 3.10** (3.10 / 3.11 tested). P1/P2 need `numpy pandas matplotlib PyYAML sgp4 pytest`; P3 and the P1 HTTP API need only the standard library. Everything runs offline after installation (the frozen TLE/SATCAT snapshots are in `P1/data/tle/`). 50k/100k P2 scenarios need ~5–8 GB RAM.

```bash
git clone https://github.com/bytebit/leo-sim.git
cd leo-sim
python3 -m pip install -r P1/requirements.txt        # same set for P2

(cd P1 && python3 -m pytest -q)                      # 16 passed
(cd P2 && python3 -m pytest -q)                      # 10 passed
(cd P3 && python3 -m pytest -q)                      # 38 passed
```

### Run the three layers

```bash
# P1 — validate the frozen TLE snapshot, analyse coverage, contacts …  (~10 s)
cd P1 && bash scripts/run_p1.sh quick && cd ..

# P2 — flow-level routing: six protocols on the 1.6k-satellite scenario (~5 s)
cd P2 && python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --outdir results/s1_compare && cd ..

# P3 — packet-level transport experiments (build slices first, then run)
cd P3
python3 scripts/run_p3_beta.py build && python3 scripts/run_p3_beta.py all       # 18 runs,  ~45 s
python3 scripts/run_p3_gamma.py all                                             # 16 runs,  ~15 s
python3 scripts/run_p3_epsilon.py build && python3 scripts/run_p3_epsilon.py all  # TLE contact gaps, ~10 s
python3 scripts/run_p3_iota.py all --budget-s 30   # CUBIC/BBR abstractions + L4-vs-K3 comparison (needs host_run data)
python3 -m leo_p3.webapp --port 8765   # console at http://127.0.0.1:8765/
```

> P2, P3-beta and P3-epsilon need `../P1` to be present (P2 imports `leo_sim` directly; the P3 experiment drivers build on the P2 trace and the P1 TLE contact tables). On Windows use WSL2 or the Docker image (the drivers are bash scripts). If the web console's tables look empty, generate the slices first (`python3 scripts/run_p3_beta.py build`).

### Run with Docker (optional)

A [`Dockerfile`](Dockerfile) (`python:3.11-slim`) installs the P1/P2 requirements, copies the repository and runs the three test suites once at build time — a successful build means the image is ready:

```bash
docker build -t leo-sim .                          # ~2-3 min (pip install + 64 tests)
docker run --rm -it leo-sim                        # interactive shell in /opt/leo-sim
docker run --rm leo-sim bash -lc "cd P2 && python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --outdir /tmp/s1_compare"
docker run --rm leo-sim bash -lc "cd P3 && python3 -m pytest -q && python3 -m leo_p3.cli --help"
# the P3 web console (the console binds 127.0.0.1 by default - use --host 0.0.0.0 inside the container):
docker run --rm -it -p 8765:8765 leo-sim python3 -m leo_p3.webapp --host 0.0.0.0 --port 8765
```

Files written inside the container disappear with `--rm`; mount a host directory (`-v "$PWD/out:/out"`) to keep results. The L4 replay (`tc netem` + `ip netns` + iperf3/quiche, scripts in `P3/results_l4_replay/`) needs a privileged Linux host, not the container; the frozen L4 results are in the repository.

### Web console

`python3 -m leo_p3.webapp --port 8765` serves a single-page, offline console (stdlib `http.server`, binds 127.0.0.1 only). Four views: **overview**, **slices** (path, per-epoch residual chart, link table, contact-gap metadata), **results** (eight summary tables), and **online run** (pick slice × protocol cbr/tcp/quic/mpquic_rr/dtn × outage 0–0.75 s × active time, get 12 metrics). API: `GET /api/overview`, `/api/slice?id=…`, `/api/experiments`; `POST /api/run`.

---

## What you can reproduce

| Stage | Experiment | Runs | Runtime (2-core VM) |
|---|---|---|---|
| **α** | CBR slice probe-rate sweeps + zero-background control; analytic checks | 2 slices | 4–6 min (script) |
| **β** | TCP-SACK / QUIC / MPQUIC / CBR on two capacity-scaled S1 slices | 18 | ~45 s |
| **γ** | Link outages (0.25/0.5 s), DTN store-and-forward, multi-flow fairness | 16 | ~15 s |
| **δ** | Outage phase sweep, DTN rate/buffer controls, periodic outages, IW-32 | 19 | ~12 s |
| **ε** | P1 contact-gap driven outages, 5,952-sat prefix TLE slice | 10 | ~10 s (+ build) |
| **ζ** | Complete 10,532-sat catalogue contact gap + resume variants | 10 | ~10 s (+ 23 s build) |
| **η** | Full-catalogue contact-gap ensemble: 18 gap-stratified events × TCP/QUIC/DTN + bootstrap 95% CI | 54 | ~3 min (chunked) |
| **θ** | ISTN-style transport metrics (in every transport summary) + L4 replay generator (`tc/netem` + `ip netns` scripts) | — | — |
| **ι** | L4 replay executed on a root host (iperf3 cubic/BBR/Reno × gap/no-gap × 3 + `tc -s` drops) vs K3; CUBIC/BBR + optional HyStart | 18 L4 + 20 K3 | L4 ~1 min on host; K3 ~90 s |
| **κ** | Measurement calibration (`scripts/calibration_check.py`); ECMP + 15 s sub-epoch (P2); parametric link budget (P1) | 2 + 6 + 16 P2 | seconds |
| **λ** | L4 repeats with 95% CI (TCP iperf3 n=12, aioquic n=7; `experiment_matrix_repeats.sh`, `quic_repeat.sh`, `l4_ci_figure.py`) and routing-epoch sweep 15/30/60/120 s on S1 + S6 full TLE (`P2/scripts/epoch_sweep.py`) | 54 + 24 host runs + 4 P2 runs | host ~4 min; P2 ~1 min |

A few numbers that illustrate the mechanism-level results:

- **Byte-exact capacity accounting (α).** Below the residual capacity a CBR probe sees zero loss and latency = propagation; above it, the drop-tail goodput plateau is reproduced by "residual × burst + 80 Mb buffer absorption" to better than 0.03 %.
- **Transport under a shared bottleneck (β).** In 1.5–3 s transfers, paced TCP/QUIC goodput is 30–61 % of the bottleneck: slow-start overshoot → halve → additive increase cannot climb back within the flow; pacing × buffer depth flips the ranking between slices; MPQUIC aggregation reaches 0.068 Gbps on `s1_maxdemand` (vs 0.035 single-path).
- **Contact gaps dominate (γ–ζ).** With a 25–35 s contact gap (P1 TLE contact table), TCP/QUIC send only what fits before the gap and recover slowly (RTO clears the scoreboard; QUIC's PTO does not shrink cwnd, but delayed-ACK RTT samples inflate srtt); DTN with enough custody storage delivers 100 % with zero loss at the price of a uniform latency shift; CBR loses 74 %. The full catalogue reverses the prefix-only view once more (see the PB paper).
- **Gap ensemble with confidence intervals (η).** Across 18 OD-distinct contact-gap events (6 each at 15/25/35 s): DTN delivers 100 % (goodput = 50 Mbps bottleneck, zero loss); QUIC delivers 100 % at 42 % retransmissions / 27 timeouts on average; TCP leaves 16.7 % of events with delivery < 1 (post-gap recovery unfinished) with 34 % retransmissions. TCP/QUIC goodput CIs overlap completely (0.0029–0.0051 Gbps) — the difference is in delivery tail, retransmissions and timeouts.
- **HyStart closes the gap (ι).** With `hystart=True` (delay-increase slow-start exit, off by default) K3-CUBIC gives 53.8 Mbps (no gap) and 38.0 Mbps (0.25 s gap) vs Linux 56.8 / 33.8 (L4/K3 = 1.05× / 0.89×) and `queue_drops` fall from 221 to 67; K3-Reno gives 43.9 / 23.8 Mbps (1.29× / 1.54×). `tc -s qdisc`: Linux drops are 0 without a gap and only at the outage hop (57/61/46 packets) with the gap, i.e. K3's no-gap losses were slow-start overshoot, not the outage.
- **L4 replay vs K3, with CUBIC/BBR abstractions (θ–ι).** The generated 7-hop replay (57.4 Mbps bottleneck, 36 ms RTT, 0.25 s outage at 0.5 s) was executed on a root host (AlmaLinux 8, kernel 4.18, iperf3 3.5, `ss` cwnd traces). Linux TCP sent 56.8 Mbps (cubic), 56.8 (reno), 56.9 (bbr) with 0 retransmits and no gap; with the gap 33.8 / 36.7 / 39.7 Mbps. K3 with the new `cc` option gives 36.0 / 36.9 / 52.3 Mbps (no gap) and 24.6 / 12.2 / 43.2 Mbps (gap): BBR matches Linux within 1.09× / 0.92×, while Reno/CUBIC are ~65 % of Linux because K3's slow start exits only on loss (no HyStart); K3-CUBIC is 2× K3-Reno after the gap. `TransportFlowSpec.cc = reno | cubic | bbr` (CUBIC: RFC 8312 β=0.7 / W_cubic / fast convergence; BBR: STARTUP→DRAIN→PROBE_BW→PROBE_RTT, bandwidth + RTprop estimates, pacing = gain × btl_bw, paced retransmissions), plus optional `hystart=True`. QUIC on the same path was replayed with aioquic 1.10 (reno/cubic only): 49.1 (cubic) / 42.2 (reno) Mbps in the first 2 s without a gap and 13.8 / 17.1 Mbps with the 0.25 s gap, vs K3-QUIC 53.9 / 37.0 and 21.4 / 20.6 Mbps (L4/K3 = 0.91 / 1.14 / 0.65 / 0.83); aioquic recovers slowly after the full-loss window. A second QUIC stack — quiche (Rust; cubic/bbr/reno, HyStart++ on by default, shaping mirrored to the server→client direction) — completes a 24 MiB download at 47.0 (bbr) / 46.1 (reno) / 27.2 (cubic with HyStart++, 46.6 with `--disable-hystart`) Mbps without a gap and 43.1 / 42.2 / 22.6 Mbps with the gap; K3-QUIC matches quiche-BBR within 0.89–0.97×. In a direction-matched quiche POST upload (client sends along the slice path; a small patch to quiche's apps defers the 200 until the request body completes) the same 24 MiB takes 4.3–4.8 s without a gap (bbr 47.2, reno 45.1, cubic 41.9 Mbps) and 5.2–6.6 s with the gap (38.9 / 33.1 / 30.6 Mbps); K3-QUIC-BBR vs quiche-BBR = 0.88–0.89×.
- **Classical IGP references (P2).** `ospf_like` (OSPF cost = reference / link bandwidth, 100 Gbps reference) assigns cost 1 to every active link (6,494/6,494 on S1, 400,158/400,158 on S5 100k, 39,486/39,486 on S6 TLE) → it degenerates to least-hop: the same hop count as `hop_count` (10.23 / 42.0 / 15.7) but, without a delay tie-break, higher latency and `max_util`; `rip_like` (pure hop count + the 15-hop RIP limit) exceeds 15 hops for 10.5 % / 84.9 % / 49.7 % of the demand — RIP is unusable at LEO scale. Results: `P2/results_beta/igp_like/`.
- **Parametric link budget (P1, κ).** `leo_sim/link_budget.py` replaces the two-step rate profile with a configurable FSPL + aperture-gain + noise + Shannon + margin + hardware-capacity chain; `isl.rate_model: link_budget` switches the topology to it (default remains the measured profile). Defaults (1550 nm, 0.5 W, 0.10 m apertures, 0.5 efficiency, 12.5 GHz, 5 dB NF, 3 dB margin, 200 Gbps cap): 500 km → 191.4, 1,000 → 166.4, 2,000 → 141.4, 5,400 → 105.6, 8,000 → 91.5 Gbps; `max_range(100 Gbps) = 6,313 km`. Cross-check on the S1 slice: ISL hop ranges 196–985 km, GS links 294–663 km; with default parameters every hop exceeds its configured capacity except the 985 km ISL hops (166.9 vs 200 Gbps) — the default budget is the optimistic “ideal optical link” side of the configured 200/100 Gbps profile.
- **ECMP and 15 s sub-epoch (P2, κ).** `ecmp` (delay-weighted) and `ecmp_hop` (hop-weighted) split demand equally over all equal-cost next hops via `RoutingSolution.splits`; on S1 the delay ECMP has **0 / 380** ODs with ties and equals SP (12.19 hops / 38.28 ms), while hop ECMP splits **88 / 380 (23 %)** of ODs (10.23 hops / 43.42 ms / max_util 1.007 vs SP 0.443) — i.e. shortest-path ECMP does not split on LEO ISLs (geometric delays are continuous), hop ECMP does but pays latency. A 15 s routing epoch (vs 60 s) leaves performance nearly unchanged (S1 SP 38.26 vs 37.54 ms, S6 SP 40.63 vs 40.58 ms) at 1.3–2.7× routing compute (S1 0.74→1.99 s; S6 11.25→15.47 s) — sub-epoch reconfiguration is cheap in path quality and its cost is control-plane, which is outside the model.
- **Measurement calibration (P3, κ).** K3 `s1_maxdemand` has a 7-hop bent-pipe path with 18.10 ms one-way delay → 36.19 ms propagation-floor RTT (K3 observed RTT p50 36.79–44.17 ms across cc). Against public Starlink measurements: WetLinks (TMA 2024) bent-pipe mean RTT 31.08 ms (Osnabrück) / 34.56 ms (Enschede) → model 1.05–1.18×; full-route 61.52 / 63.53 ms → model 0.57–0.60× (the model has no PoP/backbone); Mohan et al. (WWW 2024) bent-pipe 35–50 ms → model inside the range (1.03–1.05×), median 50 ± 16.28 ms; Bülo et al. (ICC 2024) median 40–50 ms → 0.91–0.92×. Throughput is **not** comparable (cap_scale 1e-3, user access link 100–240 Mbps not in the slice). Data: `P3/data/measurements_reference.csv`; results: `P3/results_calibration/`.
- **RTO/PTO details matter.** TCP-SACK recovery follows RFC 6675-style scoreboard reset + in-order slow start; QUIC's PTO cap (`pto_max_interval_s`) trades probe frequency against overhead — both are covered by tests.

---

## Extending the platform

- **New ISL routing protocol** → add `route_xxx(graph, flow_set, weight) -> RoutingSolution` in `P2/leo_p2/routing.py`, register it in `compute_routes`, test, run. A worked example (`hop_count`, least-hop with delay tie-break) and a step-by-step guide are in [`P2/docs/如何仿真一个新的星间路由协议.md`](P2/docs/如何仿真一个新的星间路由协议.md). On S1, `sp` averages 12.19 hops / 38.28 ms and `hop_count` 10.23 hops / 41.93 ms — a compact hop-vs-latency-vs-utilisation trade-off.
- **New transport behaviour** → subclass/branch in `P3/leo_p3/transport_engine.py` (`try_send_all`, `on_ack_*`, `on_delivery`, `on_timer`); `dtn` is the template for feedback-free protocols.
- **New scenarios / slices** → YAML in `P1/configs` + `P2/configs`; `leo_p3.slice_builder.build_slice_spec` / `build_multipath_spec`; contact gaps come from any P1 `*_contacts.csv` via `P1 edge = directed ISL id // 2`.

---

## Scope and positioning: what LEO-Sim is — and is not

LEO-Sim is a **single-machine, multi-fidelity simulator** for one family of questions: *how do TLE-driven LEO mega-constellations behave at the network and transport level?* It is deliberately not a general-purpose network simulator. What it can and cannot answer:

| Question | Answer | Where |
|---|---|---|
| Real-TLE topology, contact intervals, censoring, catalogue and selector effects | **Yes** — core strength; methodological findings in the PB paper | P1, `papers/PB` |
| Per-epoch routing **policies** at scale (10k → 50k → 100k): hops, latency, utilisation, delivery, fallback, compute time | **Yes** — six baselines + `hop_count` example + `ospf_like`/`rip_like` references; SP is the oracle bound | P2 (`learn/` ch. 5, 10) |
| Slice-level transport (CBR / TCP-SACK / QUIC / MPQUIC / DTN), outages, phases, DTN boundaries, CUBIC/BBR/HyStart, ISTN metrics | **Yes** — K3, calibrated against real stacks (ι) | P3 (α–ι) |
| Reproducible, lightweight, open artefact (stdlib-only K3, 100k-satellite epoch ≈ 20 s on 2 cores, deterministic) | **Yes** | all |
| **Control-plane dynamics** of OSPF/RIP-like protocols: hello/LSA flooding, SPF timers, convergence time, transient loops, FIB churn, distributed consistency | **No** — not simulated; only rough estimates can go into `state_summary` | — |
| Per-packet routing / reconvergence inside a path; sub-epoch topology changes (e.g. 15 s reconfiguration) | **Partially** — routing epoch configurable down to 15 s (`--routing-epoch`, results in `P2/results_beta/subepoch/`); per-packet reconvergence and control-plane convergence are not modelled | P2 (κ) |
| ECMP / multipath | **Yes (static)** — equal-cost next-hop splitting on delay (`ecmp`) or hops (`ecmp_hop`), per-OD `splits` | P2 (`results_beta/ecmp/`) |
| Parametric link budget (FSPL, aperture gain, noise, Shannon, hardware cap → range–rate curve) | **Yes** — `leo_sim/link_budget.py`, `isl.rate_model: link_budget` | P1 (κ) |
| Link budget for RF/user links, Doppler, weather, energy/thermal, 5G-NTN RAN | **No** | — |
| Calibration against public measurements | **First pass** — K3 RTT vs WetLinks / Mohan / Bülo Starlink measurements; throughput not comparable | P3 (`results_calibration/`) |

**Why classical IGPs are not a baseline.** RIP and OSPF are *control-plane* protocols; measured as pure *metrics* they degenerate on LEO ISLs: OSPF's default interface cost (reference bandwidth / link bandwidth, 100 Gbps reference) is 1 on **every** active link of this repository (100–200 Gbps ISLs, 80 Gbps GS feeders) → least-hop routing; RIP's 15-hop limit is exceeded by 10.5 % (S1), 84.9 % (S5 100k) and 49.7 % (S6 TLE) of the demand. The `ospf_like` / `rip_like` plugins exist only to show that (results in `P2/results_beta/igp_like/`); the formal baselines are SP / SRv6 / LoadAware / HierLS / GeoGrid / CGR-lite. Claims about control-plane behaviour (convergence, signalling overhead, loop freedom) need a message-level simulator such as ns-3 — LEO-Sim complements it for large-scale route computation and transport, and is not a substitute.

**How to read its numbers.** Inputs are traceable (frozen TLE/SATCAT snapshots + manifests), engines are deterministic, every table is backed by raw JSON/CSV; uncertainty is quantified only where ensembles exist (η gap ensemble, S1 demand ensemble); L4 comparisons give orders of magnitude (1–3 runs per condition), not significance. See `learn/` chapter 8 for the methodology.

---

## Modelling notes and limitations

LEO-Sim is a **simulation**, not an emulator. Known boundaries (all documented in the stage reports):

- No real kernel protocol stack inside the simulator — transport layers are slice-level abstractions (not wire-compatible). External L4 replays were executed on a root host against the same slice (see ι): iperf3 with Linux TCP CUBIC/BBR/Reno, aioquic 1.10 (QUIC reno/cubic) and quiche (QUIC cubic/bbr/reno; its download runs in the mirrored server→client direction).
- Background traffic is fluid; only the foreground flow(s) on the slice are packet-level. To keep BDPs tractable on one machine, transport experiments scale capacities and background by `cap_scale` (e.g. 1e-3 → 57 Mbps bottleneck, BDP 217 packets); comparisons are relative within a slice.
- Link capacity is a configured rate by default; an optional parametric optical link budget (FSPL, aperture gain, noise, Shannon, implementation margin, hardware cap) is available via `isl.rate_model: link_budget`. There is no RF/user-link budget, Doppler, weather, energy/thermal model or 5G-NTN RAN.
- Most published tables (α–ζ) are single deterministic runs; the η gap ensemble (bootstrap 95 % CI), the routing demand-ensemble (t intervals) and the κ calibration against public Starlink measurements add the first uncertainty/validity checks. The calibration covers RTT on one slice — it is a sanity check, not a fitted model; throughput is not comparable under `cap_scale`.
- K3 does not model routing reconvergence inside a slice; topology dynamics enter via K2 epochs and `LinkSpec.outages`.
- **No control plane.** Routing is evaluated as per-epoch route computation (policies over a per-epoch graph): OSPF/RIP-style message exchange, SPF timers, convergence transients, FIB churn and distributed state are not simulated; `state_summary` is the only place for control-plane estimates. Metric-only IGP references are provided (`ospf_like` / `rip_like`); see "Scope and positioning".

**Roadmap.** Control-plane cost models (FIB size, flooding volume, stale-route experiments) with the 15 s epoch now available → contact-plan / CGR-TEG routing → congestion-aware multipath (LoadAware with `splits`) → Doppler / RF / weather and fitted link-budget calibration → `CITATION.cff`.

---

## Documentation

| Document | Content |
|---|---|
| [`learn/`](learn/README.md) | Beginner learning section (Chinese): 10 chapters, 11 labs, glossary — start here if you are new to LEO |
| [`用户手册.md`](用户手册.md) | Full user manual (Chinese): environment, P1/P2/P3 usage, parameters, result fields, FAQ, extension guide |
| [`P3/docs/`](P3/docs/) | Nine stage reports: [`P3_阶段报告.md`](P3/docs/P3_阶段报告.md) (α), [`P3_beta_阶段报告.md`](P3/docs/P3_beta_阶段报告.md), [`P3_gamma_阶段报告.md`](P3/docs/P3_gamma_阶段报告.md), [`P3_delta_阶段报告.md`](P3/docs/P3_delta_阶段报告.md), [`P3_epsilon_阶段报告.md`](P3/docs/P3_epsilon_阶段报告.md), [`P3_zeta_阶段报告.md`](P3/docs/P3_zeta_阶段报告.md), [`P3_eta_阶段报告.md`](P3/docs/P3_eta_阶段报告.md), [`P3_theta_阶段报告.md`](P3/docs/P3_theta_阶段报告.md), [`P3_iota_阶段报告.md`](P3/docs/P3_iota_阶段报告.md) |
| [`P2/docs/`](P2/docs/) | [`P2_阶段报告.md`](P2/docs/P2_阶段报告.md), [`P2_beta_阶段报告.md`](P2/docs/P2_beta_阶段报告.md), [`如何仿真一个新的星间路由协议.md`](P2/docs/如何仿真一个新的星间路由协议.md) |
| [`LEO仿真系统设计目标与用户需求_调研.md`](LEO仿真系统设计目标与用户需求_调研.md) | Literature & standards survey: user personas, 12 design goals G1–G12, capability matrix vs Hypatia / StarryNet / xeoverse / RHONE / LEOCraft / StarPerf, gap analysis (20 sources) |
| `P1/README.md`, `P2/README.md`, `P3/README.md` | Layer-level READMEs with commands and result summaries |

Most documents are written in Chinese; code, comments and this README are in English.

---

## Publications and data

- **Huang, J.** *Baseline, Censoring, and Horizon Effects in TLE-Driven Optical ISL Topology Simulations: A Methodological Case Study.* Submitted to the *International Journal of Satellite Communications and Networking* (Wiley), 2026.
- Frozen data and code archive (complete 10,532-satellite catalogue): **DOI [10.5281/zenodo.25509369](https://doi.org/10.5281/zenodo.25509369)**

If you use LEO-Sim, please cite the repository and the paper above:

```bibtex
@misc{huang2026leosim,
  title  = {LEO-Sim: a single-machine, multi-fidelity simulator for LEO mega-constellation networks},
  author = {Huang, Junfei},
  year   = {2026},
  howpublished = {\url{https://github.com/bytebit/leo-sim}}
}
```

---

## License and acknowledgements

- **License:** MIT — see [`LICENSE`](LICENSE).
- **Data:** TLE and SATCAT snapshots come from CelesTrak (public data); frozen copies with SHA-256 manifests are kept for reproducibility.
- **Note:** AI coding assistants were used during development and documentation; the repository owner reviewed all content and takes responsibility for it.

---

*From huangjunfei @ Beijing University of Posts and Telecommunications (BUPT)*

来自 huangjunfei@北京邮电大学
