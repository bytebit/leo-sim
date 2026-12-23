# P3 — K3 分组级切片与传输引擎（alpha + beta + gamma + delta + epsilon + zeta + eta + theta + iota + kappa + lambda）

P3 在 P2 流级引擎（K2，流体队列、多 epoch 路由）之上增加“切片”级分组仿真：从一次 K2 运行的轨迹中抽取一条 OD 路径（及其备用路径），把路径上的每条有向链路变成逐分组链路，K2 的逐 epoch 链路负载作为**流体背景**注入，只通过残差容量影响分组排队与传输：

```
C_res(t) = max(0, C_eff(t) - lambda_bg(t))
```

- **K3-alpha**（`packet_engine.py`）：CBR 探测流 + FIFO 字节队列/尾部丢弃 + 逐跳传播时延；用于容量/时延/丢包的基线验证。
- **K3-beta**（`transport_engine.py`）：在同一链路模型上加入 **TCP-SACK / QUIC / MPQUIC** 传输抽象（慢启动、拥塞避免、SACK/ACK 区间丢包检测、RTO/PTO、可选 pacing、多路径调度），与 CBR 对照。
- **gamma**：链路中断窗口 `LinkSpec.outages`、**DTN 存储-转发抽象**（`protocol="dtn"`：无 ACK/cwnd/重传，逐跳保管缓冲）与多流公平性实验。
- **iota**（`TransportFlowSpec.cc`）：**CUBIC**（RFC 8312：β=0.7、`W_cubic`、Reno 友好区、fast convergence）与 **BBR**（v1 风格：STARTUP/DRAIN/PROBE_BW/PROBE_RTT、带宽与 RTprop 估计、pacing = gain×btl_bw、paced 重传）拥塞控制抽象；可选 `hystart=True`（延迟型慢启动退出，默认关）；并在 root 主机上**实测执行** L4 回放（iperf3 3.5，Linux TCP cubic/bbr/reno + `tc -s` 每跳丢包；aioquic 1.10 的 QUIC reno/cubic 推 24 MiB；quiche（Rust）的 QUIC cubic/bbr/reno 下载 24 MiB），与 K3 同切片对照。
- **lambda**（P0 收尾，`scripts/l4_ci_figure.py`）：L4 重复——iperf3 TCP 每条件 n=12（`experiment_matrix_repeats.sh`，`l4_summary.csv` 加 `*_ci95`：cubic+gap sent 34.78 ± 0.90、其余 CI≈0；recv 半宽 0.03–0.42 Mbps），aioquic QUIC 每条件 n=7（`quic_repeat.sh`，`l4_quic_repeats_summary.csv`）；图 `l4_vs_k3_ci.png`。路由周期扫描（P2 `epoch_sweep.py`）见 P2 README。
- **kappa**（`scripts/calibration_check.py`）：把 K3 切片 RTT 与公开 Starlink 实测（WetLinks TMA'24、Mohan WWW'24、Bülo ICC'24）对照，并用 P1 的 `LinkBudget` 对切片各跳的距离/容量做交叉检查（`data/measurements_reference.csv` → `results_calibration/`）。

## 目录结构

```
P3/
├── leo_p3/
│   ├── packet_engine.py      # K3-alpha：CBR 探测流、FIFO 字节队列/尾部丢弃、残差容量、逐跳传播时延
│   ├── transport_engine.py   # K3-beta：TCP-SACK / QUIC / MPQUIC 抽象（Wire 包号、ACK 区间、RTO/PTO、pacing、多路径）
│   ├── slice_builder.py      # K2→K3：OD 选择、路径/备用路径抽取、逐 epoch 背景与共享 GS 等效容量、容量缩放
│   ├── cli.py                # python3 -m leo_p3.cli build | sweep | run（K3-alpha）
│   ├── webapp.py             # 本地 Web 界面后端（标准库 http.server：/api/overview | slice | experiments | run）
│   ├── webui.html            # 单页前端（总览 / 切片 / 实验结果 / 在线试跑，离线可用）
│   └── __init__.py           # __version__ = 0.3.1-p3epsilon
├── tests/                    # pytest 38 项：packet_engine 10 + slice_builder 2 + transport_engine 23 + webapp 3
├── scripts/
│   ├── run_p3_alpha.sh       # 复现 P3-alpha 全部步骤（约 4–6 分钟）
│   ├── run_p3_alpha.py       # 可断点续跑的逐 (mode, rate) 扫描驱动
│   ├── run_p3_beta.py        # P3-beta：build / run / all / aggregate（可断点续跑，约 45 s）
│   ├── run_p3_gamma.py       # P3-gamma：outage（12 次）/ fairness（4 次）run / all / aggregate（约 15 s）
│   ├── run_p3_delta.py       # P3-delta：中断相位扫描 / DTN 速率与缓冲对照 / 周期中断 / IW-32（19 次，约 12 s）
│   ├── run_p3_epsilon.py     # P3-epsilon/zeta：P1 接触间隙驱动的切片；--dataset prefix（5,952 星）/ full（10,532 星），含 resume 变体
│   ├── run_p3_eta.py         # P3-eta：全目录接触间隙事件集成（18 事件 × tcp/quic/dtn）+ bootstrap CI
│   ├── l4_replay_gen.py      # P3-theta：L4 真实协议栈回放生成器（tc/netem + netns + iperf3/quiche 模板）
│   ├── parse_l4_replay.py    # P3-iota：解析 root 主机采集的 iperf3 JSON + ss 轨迹 → l4_summary / l4_cwnd_trajectory
│   ├── run_p3_iota.py        # P3-iota：K3 侧 tcp/quic × reno/cubic/bbr × 有无中断（12 变体）+ 与 L4 对照表
│   ├── calibration_check.py  # P3-kappa：K3 RTT / LinkBudget vs 公开 Starlink 实测（离线，读 data/measurements_reference.csv）
│   └── l4_ci_figure.py       # P3-lambda：L4 重复（n=12 TCP / n=7 aioquic）±95% CI vs K3 的图（l4_vs_k3_ci.png）
├── results/                  # P3-alpha 结果：s1_headroom、s1_maxdemand、s1_maxdemand_longburst、logs
├── results_beta/             # P3-beta 结果：slices、runs/<slice>__<variant>/、beta_summary.{csv,json}
├── results_gamma/            # P3-gamma 结果：outage/、fairness/、gamma_outage.{csv,json}、gamma_fairness.{csv,json}
├── results_delta/            # P3-delta 结果：runs/<variant>.{summary,row}.json、delta_summary.{csv,json}
├── results_epsilon/          # P3-epsilon/zeta 结果：prefix（10 个变体）与 full/（完整目录，10 个变体）的切片/元数据/runs/summary
├── results_eta/              # P3-eta 结果：p2_trace 缓存、18 个选中事件、rows.jsonl（54 行）、eta_by_protocol / eta_by_bucket（bootstrap CI）
├── results_iota/             # P3-iota：iota_k3.{csv,json}（12 行）、iota_l4_vs_k3.{csv,json}（6 行）、k3/<variant>.*
├── results_l4_replay/        # P3-theta 生成、P3-iota 在 root 主机实测的 L4 回放：脚本+manifest、host_run_2026-12-23/（raw iperf3 JSON、ss 轨迹、l4_summary.csv）
├── data/measurements_reference.csv  # kappa：公开 Starlink 实测参考数据（含来源 URL）
├── results_calibration/      # kappa：calibration_rtt.csv、calibration_link_budget.csv、calibration.json
└── docs/
    ├── P3_阶段报告.md          # alpha：模型、近似、S1 两条切片结果、限制与 P3-beta 计划
    ├── P3_beta_阶段报告.md     # beta：传输抽象、容量缩放、18 次运行结果与解读、限制与下一步
    ├── P3_gamma_阶段报告.md    # gamma：中断/DTN 存储转发、多流公平性、27 项测试
    ├── P3_delta_阶段报告.md    # delta：中断相位、DTN 速率/缓冲对照、周期中断、IW-32 对照（19 次）
    ├── P3_epsilon_阶段报告.md  # epsilon：P1 TLE 接触区间驱动的 25 s 接触中断（S6 前缀 TLE 切片）
    ├── P3_zeta_阶段报告.md     # zeta：完整 10,532 目录的 35 s 接触中断 + 间隙后 resume 恢复
    ├── P3_eta_阶段报告.md      # eta：全目录接触间隙事件集成（326 事件 → 18 抽样）+ 95% bootstrap CI
    ├── P3_theta_阶段报告.md    # theta：ISTN 指标（transfer efficiency/RTT 分位/buffer-delay %）+ L4 回放生成器
    ├── P3_iota_阶段报告.md     # iota：L4 实测（cubic/bbr/reno）vs K3 对照 + K3 的 CUBIC/BBR 抽象、测试与限制
    ├── P3_kappa_阶段报告.md    # kappa：实测校准 + 运营商优先边界（15 s 亚 epoch、链路预算、ECMP）
    └── P3_lambda_阶段报告.md   # lambda：P0 收尾——L4 重复（n=12 / n=7，CI）与 15 s 亚 epoch 扫描（PD/PC 图）
```

## 快速开始

```bash
cd P3
python3 -m pytest -q                       # 38 passed

# ---------- K3-alpha：CBR 切片 ----------
python3 -m leo_p3.cli build --p2-config ../P2/configs/s1_flow.yaml --protocol sp \
    --strategy max_headroom --outdir results/s1_headroom
python3 -m leo_p3.cli sweep --slice results/s1_headroom/slice_spec.json \
    --fractions 0.25,0.5,0.75,0.9,1.0,1.1,1.25,1.5 --probe-duration 0.02 \
    --clean-control --outdir results/s1_headroom

# ---------- K3-beta：传输模型 ----------
python3 scripts/run_p3_beta.py build       # 生成 results_beta/slices/*.json（2 条边不相交双路径切片）
python3 scripts/run_p3_beta.py all         # 18 次运行 + 聚合（可加 --budget-s 26 分段续跑）
python3 scripts/run_p3_beta.py aggregate   # 仅重算 results_beta/beta_summary.csv
python3 scripts/run_p3_beta.py run --slice s1_maxdemand --variant quic   # 单次运行

# ---------- K3-gamma：中断 / DTN 与公平性 ----------
python3 scripts/run_p3_gamma.py all        # 16 次运行 + 聚合（约 15 s；可加 --budget-s 续跑）
python3 scripts/run_p3_gamma.py run --experiment outage --variant tcp_gap0.5
python3 scripts/run_p3_gamma.py run --experiment fairness --variant tcp_quic

# ---------- K3-delta：相位/参数对照 ----------
python3 scripts/run_p3_delta.py all       # 19 次运行 + 聚合（约 12 s）
python3 scripts/run_p3_delta.py aggregate

# ---------- K3-epsilon：P1 接触区间驱动的中断 ----------
python3 scripts/run_p3_epsilon.py build   # S6 前缀 TLE 切片 + 从 P1 接触表选间隙（约 10 s）
python3 scripts/run_p3_epsilon.py all     # 10 个变体（含 resume）+ 聚合（约 10 s）
# ---------- K3-zeta：完整 10,532 目录 + resume ----------
python3 scripts/run_p3_epsilon.py build --dataset full   # 约 23 s（P2 s6_full_tle_flow.yaml，P1 s6_full_10min 接触表）
python3 scripts/run_p3_epsilon.py all --dataset full

# ---------- K3-eta：全目录接触间隙事件集成 + bootstrap CI ----------
python3 scripts/run_p3_eta.py build       # 缓存 P2 全目录 trace，枚举 326 个（OD, 间隙）事件，抽 18 个（约 15 s）
python3 scripts/run_p3_eta.py run --budget-s 20   # 54 次运行（18 事件 × tcp/quic/dtn），可续跑
python3 scripts/run_p3_eta.py aggregate   # 每协议均值 + 95% bootstrap CI + 间隙分桶

# ---------- K3-theta：ISTN 指标（已入 transport 汇总）+ L4 回放生成器 ----------
python3 scripts/l4_replay_gen.py --slice results_beta/slices/s1_maxdemand.json --cap-scale 1e-3 \
    --gap 0.25 --gap-start 0.5 --active 2.0 --outdir results_l4_replay/s1_maxdemand_gap0.25

# ---------- K3-iota：CUBIC / BBR 抽象 + L4 实测对照 ----------
python3 scripts/parse_l4_replay.py          # 解析 host_run_2026-12-23/ 的 raw → l4_summary / l4_cwnd_trajectory / l4_qdisc_drops / l4_quic_summary
python3 scripts/run_p3_iota.py all --budget-s 30    # 12 变体：tcp/quic × reno/cubic/bbr × nogap/gap0.25（可续跑）
python3 scripts/run_p3_iota.py aggregate            # → results_iota/{iota_k3.csv,iota_l4_vs_k3.csv}
# 重跑 L4（root 主机）：bash results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/experiment_matrix.sh

# ---------- K3-kappa：实测校准（离线，约 1 秒） ----------
python3 scripts/calibration_check.py        # → results_calibration/{calibration_rtt.csv,calibration_link_budget.csv,calibration.json}

# ---------- K3-lambda：L4 重复（先解析 raw）与图 ----------
python3 scripts/parse_l4_replay.py          # 重写 l4_summary.csv（含 *_ci95）、l4_quic_reps.csv、l4_quic_repeats_summary.csv
python3 scripts/l4_ci_figure.py             # → host_run_2026-12-23/l4_vs_k3_ci.png

# ---------- 本地 Web 界面（使用手册：../用户手册.md） ----------
python3 -m leo_p3.webapp --port 8765       # 浏览器打开 http://127.0.0.1:8765/
```

`--strategy` 可选 `max_headroom`（默认，路径最小残差最大）、`max_demand`、`min_demand`、`median_demand`，或用 `--od src_k,dst_k` 显式指定 OD。`--clean-control` 会额外运行一份把 K2 背景置零的容量对照（只对 `--clean-fractions` 指定的分位，默认 0.25/1.0/1.5）。

## 模型与明确的近似（alpha）

- 背景是**流体**：不排队、不产生分组事件，只把链路容量降到 `C_eff(t) − λ_bg(t)`。
- 链路为 FIFO 字节队列，超出 buffer 的到达按**尾部丢弃**处理；buffer 由 `buffer_ms × C_eff` 给出。
- 残差速率在分组**开始服务时**采样；背景在分组传输途中变化时，下一个分组才生效（抢占/速率变化事件属于后续工作）。
- 当残差为 0 时，链路在下一个背景台阶边界自动重试（`RETRY` 事件），不会永久卡死。
- 每个分组的时延 = 源端生成 → 逐跳排队 + 序列化 + 传播（包括最后一跳的出口传播时延）。
- 地面站馈电链路的 `C_eff(t)` 复现 P2-beta 的共享 GS 记账：未过载时取 GS 总容量，过载时按负载比例分配到各逻辑馈电边。
- 尚未包含：AQM/ECN、控制面与路由重收敛、L4 真实协议栈切片。

## 传输模型（beta）

`TransportFlowSpec(protocol="tcp"|"quic"|"mpquic", paths=[...], packet_bytes=1200, app_rate_gbps, pacing, scheduler, ...)`：

- **TCP-SACK**：数据序号空间（重传复用 `seq`）；累积 ACK + SACK 区间；同一 `seq` 之上 ≥3 个更大序号已确认 → 丢失（每个 `seq` 至多每 RTT 重传一次）；慢启动 / 拥塞避免；新丢包事件时 `ssthresh = cwnd/2`（时间标记恢复）；RFC 6298 RTO（50 ms–2 s，指数退避）；延迟 ACK（单包 40 ms，两包立即）；重复段立即 ACK。
- **QUIC**：`wire` 包号与 `seq` 分离（每路径独立，重传用新 `wire`）；ACK 帧 = 累积 `wire` + 区间；RFC 9002 风格丢包检测（包阈值 3 或 `9/8·max(srtt, latest_rtt)` 时间阈值）；PTO = `srtt + max(4·rttvar, G) + max_ack_delay` 指数退避；NewReno 类窗口（减半、2 MSS 下限）；逐包 ACK。
- **MPQUIC**：每路径独立 cwnd/`wire`/丢包检测/恢复，流级 `seq` 共享；调度器 `round_robin`（cwnd 与令牌都可用才发）、`min_rtt`（优先 `srtt` 最小且 cwnd 未满的路径，令牌不足则等待首选路径，仅在首选 cwnd 满时溢出）、`redundant`（每 `seq` 在所有路径各发一份，接收端按 `seq` 去重）。
- **Pacing**（选项，beta 实验默认开）：令牌桶 `rate = gain·cwnd/srtt`（慢启动 gain 2.0、拥塞避免 1.25，突发 10 MSS），仅作用于新数据。
- `pto_max_interval_s`（选项，默认 `None`）：给 QUIC/MPQUIC 的 PTO 指数退避设上限（epsilon 接触实验中取 1.0 s）。
- **ISTN 指标**（每流汇总）：`transfer_efficiency`（=1−重传率）、RTT 分位 `rtt_ms_p50/p90/p95/p99`（`rtt_ms_mean`、`rtt_min_ms`、`rtt_samples`）、`buffer_delay_pct` = 100·(mean RTT − min RTT)/min RTT（RFC 6349 式基线近似）。
- ACK 只走反向传播时延（不排队、不丢失）；无握手、流控、HOL、AQM/ECN。

**容量缩放**：传输实验对切片容量与背景同乘 `cap_scale`（`s1_maxdemand` 1e-3、`s1_headroom` 5e-4），保持残差/容量比例、buffer 时间与传播时延不变，把 BDP 从真实的 650k–1.6M 分组缩到 217/405 分组以便在 2 核 VM 上计算；同一切片内所有协议一致，结论是相对比较（详见 beta 报告 §3、§7）。

## 与 P2 的接口

`P2/leo_p2/flow_engine.run_flow_simulation(..., collect_epoch_loads=True)` 额外返回 `epoch_loads`（每个 epoch 有向边负载 Gbps）、`epoch_times`、`paths_first`（`(src_k, dst_k) → [有向边 id]`）、`active_gs_indices`。`slice_builder` 用首个 epoch 的 `build_epoch_graph` 取回边类型（ISL/GS）、标称容量、传播时延与 GS 连接关系；边 id 在 epoch 间稳定（`n_dir = 2E + 2KA`）。`build_multipath_spec` 在同一切片上用“主路径边重罚 + Dijkstra”生成 1 条边不相交备用路径。P3 只读取这些字段，不改动 P2 的路由与流量生成。

## Web 界面与使用手册

```bash
cd P3 && python3 -m leo_p3.webapp --port 8765    # 浏览器打开 http://127.0.0.1:8765/
```

- 纯标准库 `http.server` + 单页 `webui.html`，只监听 `127.0.0.1`，不联网、不写结果目录。
- 四个视图：**总览**（阶段/统计/P1→P2→K3 流水线）、**切片**（6 个切片规格：OD/跳数/瓶颈/逐 epoch 最小残差柱状图/路径拓扑/链路明细，接触切片附 gap 元数据）、**实验结果**（8 张汇总表：alpha×2、beta、gamma×2、delta、epsilon、zeta）、**在线试跑**（选切片 + 协议 cbr/tcp/quic/mpquic_rr/dtn + 中断 0–0.75 s + 活跃 0.5–2.5 s，服务端同步仿真并返回 12 项指标）。
- API：`GET /api/overview`、`GET /api/slice?id=…`、`GET /api/experiments`、`POST /api/run`（JSON：`{slice, protocol, gap_s, active_s}`）。
- 全系统使用手册见 [../用户手册.md](../用户手册.md)。

## 结果摘要

- **alpha**（[docs/P3_阶段报告.md](docs/P3_阶段报告.md)）：S1 两条切片（22 跳 59.6 ms、7 跳 18.1 ms），20 ms 探测。≤1.0× 残差时 100% 送达、时延 = 传播时延；1.1–1.5× 时 drop-tail 丢包、goodput 饱和（72.83 / 62.94 Gbps），饱和值可由“残差×突发 + 80 Mb 缓冲吸收”逐字节复算（误差 < 0.03%）；60 ms 长突发检验与解析式一致。
- **beta**（[docs/P3_beta_阶段报告.md](docs/P3_beta_阶段报告.md)）：S1 双路径切片，`cap_scale` 后瓶颈 32.6–57.4 Mbps、BDP 217/405 分组，9 变体 × 2 切片共 18 次运行。CBR 1.0× 100% 送达、1.25× ~19% 丢包（p95 排队 +26–28 ms）；TCP-SACK / QUIC 全部送达（重传率 2–10%），paced 单路径 goodput 为瓶颈的 30–61%（慢启动超调→减半→拥塞避免在 1.5–3 s 短传输内爬不回 BDP），未 pacing 的 quic 在 maxdemand 上为 91%、在 headroom 上仅 30%——pacing×缓冲深度的交互使排序在两切片间翻转；MPQUIC 多路径聚合的 goodput 高于任一条单路径变体（maxdemand 0.068 vs 0.035–0.052 Gbps；headroom 0.029–0.037 vs 0.010–0.015 Gbps，`min_rtt` 在 headroom 上最优、p95 81.6 ms），`redundant` 把每包发两份、以约一半 goodput 为代价。
- **gamma**（[docs/P3_gamma_阶段报告.md](docs/P3_gamma_阶段报告.md)）：s1_maxdemand 切片、出口 GS 边中断 0 / 0.25 / 0.5 s（`active 2.0 s`）。DTN 存储-转发（保管缓冲 1000 ms、源速率 1.0× 残差）goodput 恒为 0.0574 Gbps、零丢包/重传，时延 p50=p95 整体平移 gap（18.7 → 268.7 / 518.7 ms）；CBR 1.0× 送达率 0.88 / 0.76（浅缓冲丢包 1413 / 2909）；TCP 因 RTO 清空 scoreboard、cwnd 压到 1 MSS 与指数退避，goodput 降到 0.0122 / 0.0109（33% / 30%）；QUIC 的 PTO 不缩窗 + 时间阈值丢包检测恢复更快，0.0206 / 0.0174（56% / 47%）。多流：2×TCP、2×QUIC、TCP+QUIC、2×MPQUIC(rr) 的 Jain 0.935–0.975，总 goodput 0.0328 / 0.0518 / 0.0335 / 0.0861 Gbps；TCP 的 RTO 恢复已按 RFC 6675 风格重构（清空 scoreboard 后按序慢启动重传）。
- **delta**（[docs/P3_delta_阶段报告.md](docs/P3_delta_阶段报告.md)）：19 次确定性对照。中断相位：0.3 s（慢启动超调点）时 TCP/QUIC goodput 只剩无中断的 29% / 34%，0.7–1.1 s（稳态）时为 47–68%——代价由“中断时在途分组数”决定，且 TCP/QUIC 相对排序随相位翻转。DTN 对照：源速率 0.8× 瓶颈时 0.5 s 中断后时延呈衰减尾巴（p50 318.5 / max 514.5 ms，零丢包）；把保管缓冲降到 10 ms 后 DTN 与 CBR 逐位相同（送达率 0.88 / 0.76、丢包 1413 / 2909），说明零丢包来自存储而非协议名。周期中断（0.75 s/2 s 不可用）：TCP 0.0065、QUIC 0.0083 Gbps（重传率 39% / 23%），DTN 0.0574 Gbps 但时延 768 ms 常数平移，CBR 送达率 0.63。IW-32 无中断对照：QUIC 0.0359（≈IW-10），TCP 0.0224（IW-10 的 61%）。
- **epsilon**（[docs/P3_epsilon_阶段报告.md](docs/P3_epsilon_阶段报告.md)）：P1 真实接触轨迹驱动——S6 前缀 TLE 世界（5,952 星、11,656 条 ISL 边）的 `s6_10min` 接触表有 531 个接触间隙（15–35 s，中位 25 s；S1 Walker 90 min 表则没有任何间隙）。选 OD 12→13（36 跳，63.45 ms，epoch 8 路径最小残差 75.04 Gbps，`cap_scale=6.66e-4` → 50 Mbps），把 25 s 间隙 [530, 555] s 映射为边 8942 的 `outages`。结果：无间隙时 DTN/CBR 0.0500、TCP 0.0141、QUIC 0.0184 Gbps；有间隙时 TCP/QUIC 各只发出 310 包（15 次 RTO / 26 次 PTO，重传率 36% / 32%），间隙后全部送达但 goodput 0.0015；DTN 用 3000 ms 保管缓冲送完全部 10,417 个 bundle（零丢包，p50 25.21 s / p95 25.48 s）；CBR 送达率 0.257（丢 7,739）。
- **zeta**（[docs/P3_zeta_阶段报告.md](docs/P3_zeta_阶段报告.md)）：完整 10,532 TLE 目录（新增 `P2/configs/s6_full_tle_flow.yaml`，20,550 条 ISL 候选边、1,403 个接触间隙），选 OD 13→17（12 跳、19.18 ms、epoch 6 路径最小残差 80 Gbps、`cap_scale=6.25e-4` → 50 Mbps），35 s 间隙 [370, 405] s。无间隙：TCP 0.0190、QUIC 0.0301、DTN/CBR 0.0500 Gbps（p50≈20.3 ms）；有间隙：TCP 0.0057、QUIC 0.0069 Gbps（送达率 1.0；21 次 RTO / 38 次 PTO，重传率 23% / 19%；QUIC 的 srtt 被延迟 ACK 拉到 35 s），DTN 0.0500、p50=p95=35.02 s、零丢包，CBR 送达率 0.254（丢 7,770）。resume 变体（间隙后再发 1 s）：TCP 新发 508 包（1,180→1,688，从 1 MSS 慢启动），QUIC 只新增 14 包（1,443→1,457，srtt 5.4 s 污染 + 拥塞避免爬升）；前缀数据集上两者接近（+51 / +57），说明 resume 排序依赖 RTT 与恢复时 srtt 状态。
- **eta**（[docs/P3_eta_阶段报告.md](docs/P3_eta_阶段报告.md)）：完整 10,532 目录的接触间隙事件集成——326 个（OD，间隙）事件（194 个 OD，15/25/35 s 三种间隙），按间隙长度分层、OD 互不重复抽 18 个 × {tcp, quic, dtn} = 54 次运行，bootstrap 95% CI：DTN 18/18 送达 1.000、goodput 0.0500 Gbps [0.0500, 0.0500]、零重传/超时（时延 ≈ 间隙 + 50 ms）；QUIC 送达 1.000 [1.000, 1.000]、goodput 0.0040 [0.0030, 0.0051]、超时均值 27.2；TCP 送达 0.986 [0.970, 1.000]（16.7% 事件 <1）、goodput 0.0038 [0.0029, 0.0048]、超时均值 15.4。goodput 的 CI 在 TCP/QUIC 间完全重叠，二者差异体现在送达尾部/重传/超时上。
- **theta**（[docs/P3_theta_阶段报告.md](docs/P3_theta_阶段报告.md)）：ISTN 风格指标进入传输汇总（`transfer_efficiency`、`rtt_ms_p50/p90/p95/p99`、`buffer_delay_pct`）——s1_maxdemand 1.5 s 运行中 TCP 效率 0.955 / p95 37.97 ms / 缓冲时延 1.08%，QUIC 效率 0.967 / p95 48.03 ms / 3.05%；L4 回放生成器 `l4_replay_gen.py` 把切片 + 间隙翻译为 `tc netem`+`ip netns` 测试台（`setup.sh`/`outage.sh`/`run.sh`/`cleanup.sh`，s1_maxdemand 7 跳 18.09 ms、hop6 57444 kbit/s / 1.964 ms / 83 包），已 `bash -n` 语法检查（本沙箱无 netns 权限，需在 root 机执行）。
- **iota**（[docs/P3_iota_阶段报告.md](docs/P3_iota_阶段报告.md)）：L4 回放在 root 主机实测——cubic/bbr/reno × 有无 0.25 s 中断 × 3 次，sent 56.76/56.85/56.76 Mbps（无中断，0 重传）、33.82/39.65/36.69 Mbps（有中断；重传 162/396/470）；`tc -s` 显示 Linux 无中断时 0 丢包、有中断只有 hop6 丢 57/61/46 包。K3 同切片（`cc` = reno/cubic/bbr，默认无 HyStart）：36.9/52.3/36.0 Mbps（无中断，queue_drops 191/302/221）、12.2/43.2/24.6 Mbps（有中断）。BBR 与 Linux 最接近（L4/K3 = 1.09× 与 0.92×）；Reno/CUBIC 无中断时只有 Linux 的 ~65%（K3 无 HyStart，慢启动只靠丢包退出）。加 `hystart=True` 后：cubic 53.8/38.0 Mbps（L4/K3 = 1.05×/0.89×，drops 67/216）、reno 43.9/23.8 Mbps（1.29×/1.54×）；默认仍为 `hystart=False` 以保持既有结果不变。QUIC（aioquic 1.10，reno/cubic）：L4 前 2 s 吞吐 49.1（cubic 无中断）/13.8（cubic 0.25 s 中断）/42.2（reno 无中断）/17.1（reno 0.25 s 中断）Mbps，K3 quic 为 53.9/21.4/37.0/20.6 Mbps（L4/K3 = 0.91/0.65/1.14/0.83）；aioquic 无 BBR。再用 quiche（Rust；HyStart++ 默认开；反转整形方向镜像 n7→n0）下载 24 MiB：cubic 27.2（HyStart++ 开）/ 22.6 Mbps（有中断）、`--disable-hystart` 46.6、bbr 47.0/43.1、reno 46.1/42.2 Mbps（完成时平均）；K3 quic 与 quiche 的 bbr 为 0.89–0.97×、cubic gap 1.06×、reno 2.05×（gap）。同方向（quiche POST 上传，需给 apps 的 common.rs 打 POST 补丁）24 MiB：无中断 cubic 4.811 s/41.9、bbr 4.265 s/47.2、reno 4.462 s/45.1 Mbps；0.25 s 中断 cubic 6.580 s/30.6、bbr 5.171 s/38.9、reno 6.074 s/33.1 Mbps；K3-QUIC-BBR = 0.88–0.89×。P3 测试 38 项。
- **kappa**（[docs/P3_kappa_阶段报告.md](docs/P3_kappa_阶段报告.md)）：实测校准 + 面向运营商的 4 个边界。校准：K3 `s1_maxdemand` 7 跳弯管路径传播下限 RTT 36.19 ms（观测 p50 36.79–44.17 ms）vs WetLinks 弯管均值 31.08/34.56 ms（1.05–1.18×）、全程 61.52/63.53 ms（0.57–0.60×，模型无 PoP/骨干）、Mohan 弯管 35–50 ms（区间内）、Bülo 中位 40–50 ms（0.91–0.92×）；吞吐不可比。另：P1 参数化 `LinkBudget`（`isl.rate_model: link_budget`；S1 切片各跳 196–985 km，默认参数下仅 985 km ISL 跳 166.9 < 200 Gbps）、P2 `ecmp`/`ecmp_hop`（S1 时延并列 0/380 → =SP；等跳 88/380 分流）、P2 15 s 亚 epoch（S1 38.26 vs 37.54 ms，算路 0.74→1.99 s；S6 40.63 vs 40.58 ms，11.25→15.47 s）。P3 测试仍为 38 项。
- **lambda**（[docs/P3_lambda_阶段报告.md](docs/P3_lambda_阶段报告.md)）：L4 重复与路由周期扫描。TCP n=12：无中断 sent 56.76–56.85 Mbps（CI 0）、recv 49.94–50.53（半宽 0.03–0.17）；+0.25 s 间隙 sent reno 36.69±0.00、bbr 39.65±0.00、cubic 34.78±0.90（双峰 33.82/36.69），L4/K3 goodput 0.92–3.01×；cubic+gap 1.41±0.04×。aioquic n=7：cubic no-gap 48.68±0.40（完成 3.90±0.02 s）、gap 14.49±0.68；reno 41.37±0.61、17.16±0.08 Mbps@2s。15 s 亚 epoch 扫描：S1 SP 算路 0.511（120 s）→1.987 s（15 s），线性 0.042 s/epoch + 0.32 s；时延极差 <2%；S6 11.3–15.5 s 固定开销主导。图：`l4_vs_k3_ci.png`（PD）、`P2/results_beta/subepoch/epoch_sweep.png`（PC）。
