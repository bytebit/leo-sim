# LEO-Sim

**面向低轨巨型星座网络的单机、多保真模拟器。**

真实 TLE 拓扑与接触区间（P1）→ 流级路由（P2，*K2*）→ 分组级切片，含 CBR / TCP-SACK / QUIC / MPQUIC / DTN 抽象（P3，*K3*），并附带本地 Web 控制台。

> 研究原型 —— 2026 年 12 月，α–κ 增量。P1 16 项测试 · P2 10 项测试 · P3 38 项测试（全部通过）。

[English](README.md) | **简体中文**

---

## 刚接触 LEO？从 [`learn/`](learn/README.md) 开始

如果你是刚进入低轨卫星网络方向的同学，先读中文学习区 [`learn/`](learn/README.md)。它按模拟器使用的顺序，把本仓库涉及的每一个专业名词都从零讲清楚：

- **10 章正文** —— 轨道与开普勒、Walker 合成星座 · TLE 与 SGP4 · 坐标系、时间与可见性 · 激光星间链路与接触区间 · 图与路由 · OD 流量与流级仿真（K2）· **什么是 K3 切片**与分组传输（CBR/TCP/QUIC/MPQUIC/DTN、CUBIC/BBR/HyStart、L4 回放）· 统计口径与可复现 · 动手 Lab · **如何接入并测试一个新路由协议**
- **11 个 Lab** —— 可直接运行的命令：解剖一条 TLE、Walker vs TLE 拓扑、接触删失、硬件参数灵敏度、六种路由协议、注册新协议 `hop_count`、切片扫描、0.5 s 中断下的 TCP/QUIC/DTN、bootstrap 置信区间、读 iota 的 L4-vs-K3 对照、编写并测试自己的路由协议
- **[术语表](learn/术语表.md)** —— 约 170 个中英对照词条，一句话解释 + 章节出处
- 三条阅读路线：约 40 分钟速览 · 约 3 小时入门（第 1–7 章 + Lab 1/3/5）· 约 1 周精读

关键术语首次出现时给出英文原名，Lab 命令与编程语言无关。发现讲得不对或不清楚，欢迎提 issue。

---

## 为什么是 LEO-Sim

现有文献分成两类：**流级/分析型设计工具**能扩展到数万颗卫星，却看不到协议动力学；**容器/虚拟机仿真器**能跑真实协议栈，但单机只能到几百到约一千颗卫星。LEO-Sim 走第三条路：做一座 **simulation-first 的“桥”**，由共享同一时间轴与同一套数据的三层组成。

- **真实、可追溯的星座。** 冻结 TLE 快照（前缀 5,952 颗与完整活跃目录 10,532 颗，按 SATCAT 状态过滤）+ SGP4，并与 Walker 合成星座对照；Kepler + J2 传播、TEME→ECEF。
- **终端受限的激光 ISL 拓扑。** kNN 候选经最大距离、地球遮挡、跟踪角速度与每星终端数约束过滤，并计入捕获/释放时延；输出 ISL 与地面站接触区间（标注右删失）。
- **同一路径上的两种保真度。** 多 epoch 的**流级**引擎（流体队列、六种路由基线、共享关口站容量）与**分组级切片**：把一条 OD 路径（外加一条边不相交的备用路径）变成排队网络，由流级负载轨迹驱动。
- **有机制级证据的传输抽象。** CBR、TCP-SACK、QUIC（RFC 9002 风格丢包检测 + PTO）、MPQUIC（round-robin / min-RTT / redundant）、DTN 存储-转发；pacing、RTO/PTO，以及逐字节的解析一致性核对。
- **接触/中断研究。** `LinkSpec.outages` 中断窗口可由 P1 TLE 接触表直接驱动——15–35 s 接触间隙、周期中断、间隙后 resume——比较 TCP、QUIC、DTN 与 CBR。
- **ISTN 风格的传输指标。** 每个传输汇总都报告 `transfer_efficiency`（= 1 − 重传率）、RTT 分位（`rtt_ms_p50/p90/p95/p99`，附 `rtt_ms_mean`、`rtt_min_ms`、`rtt_samples`）与 `buffer_delay_pct` = 100·(mean RTT − min RTT)/min RTT——对应 IETF BMWG ISTN 传输基准草案的关键列。
- **可复现、轻量。** 确定性引擎、CSV/JSON 输出、可断点续跑的实验驱动、纯标准库的本地 Web 控制台与完整用户手册；分组级层**除 Python 标准库外不依赖任何第三方包**。

---

## 仓库结构

```
P1/        轨道与拓扑内核：TLE/SGP4、Walker、终端受限 ISL、接触区间、
           CLI + HTTP 查询 API + 静态看板 + 参数化链路预算       （leo_sim，16 项测试）
P2/        K2 流级引擎：6 种路由基线、流体队列、故障注入、
           P2-beta（共享 GS 容量、IPF 流量、CGR-lite）+ ECMP / 15 s 亚 epoch
                                                              （leo_p2，10 项测试）
P3/        K3 分组级切片引擎 + 传输抽象 + 实验（α 到 κ） + Web 控制台
           α（CBR）· β（TCP/QUIC/MPQUIC）· γ（中断/DTN/公平性）· δ（相位/参数）
           · ε/ζ（P1 接触间隙驱动，前缀与完整目录）
           · η（全目录间隙事件集成 + bootstrap 95% CI）· θ（ISTN 指标、L4 回放生成器）
           · ι（root 主机实测 L4 回放 vs K3；CUBIC/BBR 拥塞控制抽象）
           · κ（对照 Starlink / WetLinks 实测校准；运营商优先边界）
                                                              （leo_p3，38 项测试）
learn/    初学者学习区（中文）：10 章正文、11 个 Lab、约 170 词术语表
P1/configs, P2/configs            场景 YAML（s0 smoke、s1 1.6k、s4 50k、s5 100k、s6 TLE 等）
P3/scripts                        可续跑的实验驱动（alpha … iota）
P3/leo_p3/webapp.py, webui.html   本地 Web 控制台
P3/docs/, P2/docs/                阶段报告与操作指南（中文）
用户手册.md                        全系统使用手册（中文）
LEO仿真系统设计目标与用户需求_调研.md   设计目标/用户需求调研（20 条出处）
README.md / README.zh-CN.md       英文 / 中文 README
Dockerfile, .dockerignore         可选容器镜像（python:3.11-slim；构建时跑测试）
```

---

## 快速开始

环境要求：**Python ≥ 3.10**（3.10 / 3.11 均验证）。P1/P2 需要 `numpy pandas matplotlib PyYAML sgp4 pytest`；P3 与 P1 的 HTTP API 只用标准库。安装后全部离线可跑（冻结的 TLE/SATCAT 快照在 `P1/data/tle/`）；50k/100k 的 P2 场景需要约 5–8 GB 内存。

```bash
git clone https://github.com/bytebit/leo-sim.git
cd leo-sim
python3 -m pip install -r P1/requirements.txt        # P2 使用同一组依赖

(cd P1 && python3 -m pytest -q)                      # 16 passed
(cd P2 && python3 -m pytest -q)                      # 10 passed
(cd P3 && python3 -m pytest -q)                      # 38 passed
```

### 运行三层

```bash
# P1 —— 校验冻结 TLE 快照、分析覆盖与接触区间 …  （约 10 s）
cd P1 && bash scripts/run_p1.sh quick && cd ..

# P2 —— 流级路由：1.6k 卫星场景上六种协议对比（约 5 s）
cd P2 && python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --outdir results/s1_compare && cd ..

# P3 —— 分组级传输实验（先构建切片，再运行）
cd P3
python3 scripts/run_p3_beta.py build && python3 scripts/run_p3_beta.py all       # 18 次运行，约 45 s
python3 scripts/run_p3_gamma.py all                                             # 16 次运行，约 15 s
python3 scripts/run_p3_epsilon.py build && python3 scripts/run_p3_epsilon.py all  # TLE 接触间隙，约 10 s
python3 scripts/run_p3_iota.py all --budget-s 30   # CUBIC/BBR 抽象 + 与 L4 实测对照（需要 host_run 数据）
python3 -m leo_p3.webapp --port 8765   # 浏览器打开 http://127.0.0.1:8765/
```

> P2、P3-beta、P3-epsilon 需要同级的 `../P1`（P2 直接 import `leo_sim`；P3 的实验驱动依赖 P2 轨迹与 P1 的 TLE 接触表）。Windows 下请用 WSL2 或 Docker 镜像（驱动脚本是 bash）。Web 界面表格为空时，先 `python3 scripts/run_p3_beta.py build` 生成切片。

### 用 Docker 运行（可选）

根目录的 [`Dockerfile`](Dockerfile)（`python:3.11-slim`）会安装 P1/P2 依赖、复制仓库，并在**构建时**跑一遍三层测试——构建成功即代表镜像可用：

```bash
docker build -t leo-sim .                          # 约 2–3 分钟（pip 安装 + 64 项测试）
docker run --rm -it leo-sim                        # 进入容器的 /opt/leo-sim
docker run --rm leo-sim bash -lc "cd P2 && python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --outdir /tmp/s1_compare"
docker run --rm -it -p 8765:8765 leo-sim python3 -m leo_p3.webapp --host 0.0.0.0 --port 8765
```

容器里写的文件随 `--rm` 消失；要保留就挂载宿主目录（`-v "$PWD/out:/out"`）。L4 回放（`tc netem` + `ip netns` + iperf3/quiche，脚本在 `P3/results_l4_replay/`）需要一台有权限的 Linux 主机，而不是容器；回放的冻结结果已在仓库里。

### Web 控制台

`python3 -m leo_p3.webapp --port 8765` 提供单页、离线的控制台（标准库 `http.server`，只监听 127.0.0.1）。四个视图：**总览**、**切片**（路径、逐 epoch 残差柱状图、链路明细、接触间隙元数据）、**实验结果**（八张汇总表）、**在线试跑**（选切片 × 协议 cbr/tcp/quic/mpquic_rr/dtn × 中断 0–0.75 s × 活跃时长，返回 12 项指标）。API：`GET /api/overview`、`/api/slice?id=…`、`/api/experiments`；`POST /api/run`。

---

## 可以复现什么

| 阶段 | 实验 | 运行数 | 耗时（2 核虚拟机） |
|---|---|---|---|
| **α** | CBR 切片探测速率扫描 + 零背景对照；解析核对 | 2 条切片 | 4–6 分钟（脚本） |
| **β** | 两条容量缩放 S1 切片上的 TCP-SACK / QUIC / MPQUIC / CBR | 18 | 约 45 s |
| **γ** | 链路中断（0.25/0.5 s）、DTN 存储-转发、多流公平性 | 16 | 约 15 s |
| **δ** | 中断相位扫描、DTN 速率/缓冲对照、周期中断、IW-32 | 19 | 约 12 s |
| **ε** | P1 接触间隙驱动中断，5,952 颗前缀 TLE 切片 | 10 | 约 10 s（另加 build） |
| **ζ** | 完整 10,532 颗目录接触间隙 + resume 变体 | 10 | 约 10 s（另加 23 s build） |
| **η** | 全目录接触间隙事件集成：按间隙长度分层 18 事件 × TCP/QUIC/DTN + bootstrap 95% CI | 54 | 约 3 分钟（分段） |
| **θ** | ISTN 风格传输指标（进入每个传输汇总）+ L4 回放生成器（`tc/netem` + `ip netns` 脚本） | — | — |
| **ι** | 在 root 主机执行 L4 回放（iperf3 cubic/BBR/Reno × 有无中断 × 3 + `tc -s` 丢包）并与 K3 对照；CUBIC/BBR + 可选 HyStart 抽象 | 18 次 L4 + 20 次 K3 | L4 主机约 1 分钟；K3 约 90 s |
| **κ** | 实测校准（`scripts/calibration_check.py`）；ECMP + 15 s 亚 epoch（P2）；参数化链路预算（P1） | 2 + 6 + 16 次 P2 | 数秒 |
| **λ** | 带 95% CI 的 L4 重复（TCP iperf3 n=12、aioquic n=7；`experiment_matrix_repeats.sh`、`quic_repeat.sh`、`l4_ci_figure.py`）与 S1 + S6 完整 TLE 的路由周期扫描 15/30/60/120 s（`P2/scripts/epoch_sweep.py`） | 54 + 24 次主机运行 + 4 次 P2 | 主机约 4 分钟；P2 约 1 分钟 |

几个能体现“机制级结论”的数字：

- **逐字节的容量记账（α）。** 残差容量以下 CBR 探测流零丢包且时延=传播时延；超过后，drop-tail 的 goodput 平台可由“残差 × 突发时长 + 80 Mb 缓冲吸收”复算，误差 < 0.03%。
- **共享瓶颈下的传输（β）。** 在 1.5–3 s 的短传输中，pacing 后的 TCP/QUIC goodput 只有瓶颈的 30–61%：慢启动超调 → 减半 → 拥塞避免在流结束前爬不回 BDP；pacing × 缓冲深度的交互会让排序在两条切片间翻转；MPQUIC 聚合在 `s1_maxdemand` 上达到 0.068 Gbps（单路径 0.035）。
- **接触间隙主导结局（γ–ζ）。** 25–35 s 的接触间隙（来自 P1 TLE 接触表）下，TCP/QUIC 只能发出间隙前的数据、恢复缓慢（RTO 清空 scoreboard；QUIC 的 PTO 不缩窗，但延迟 ACK 会把 srtt 抬高）；DTN 在保管存储足够时 100% 送达、零丢包，代价是时延整体平移；CBR 丢失 74%。完整目录与仅前缀目录的结论还会再次反转（见 PB 论文）。
- **带置信区间的间隙集成（η）。** 18 个 OD 互不重复的接触间隙事件（15/25/35 s 各 6 个）：DTN 100% 送达（goodput = 50 Mbps 瓶颈、零丢包）；QUIC 100% 送达但平均重传率 42%、超时 27 次；TCP 有 16.7% 的事件送达 < 1（间隙后恢复未完成），重传率 34%。TCP/QUIC 的 goodput CI 完全重叠（0.0029–0.0051 Gbps）——差异在送达尾部、重传与超时上。
- **HyStart 补上差距（ι）。** `hystart=True`（延迟上升退出慢启动，默认关）之后 K3-CUBIC 为 53.8 Mbps（无中断）/ 38.0 Mbps（0.25 s 中断），Linux 是 56.8 / 33.8（L4/K3 = 1.05× / 0.89×），`queue_drops` 从 221 降到 67；K3-Reno 为 43.9 / 23.8 Mbps（1.29× / 1.54×）。`tc -s qdisc` 显示 Linux 无中断时 0 丢包、有中断只在中断跳丢 57/61/46 包——即 K3 无中断时的丢包是慢启动过冲，不是中断。
- **L4 回放 vs K3，以及 CUBIC/BBR 抽象（θ–ι）。** 生成的 7 跳回放（瓶颈 57.4 Mbps、RTT 36 ms、0.5 s 起 0.25 s 中断）在 root 主机上实测（AlmaLinux 8、内核 4.18、iperf3 3.5、`ss` cwnd 轨迹）。Linux TCP：无中断时 cubic/reno/bbr 发送 56.8/56.8/56.9 Mbps、0 重传；有中断时 33.8/36.7/39.7 Mbps。K3 新增的 `cc` 选项给出 36.0/36.9/52.3 Mbps（无中断）、24.6/12.2/43.2 Mbps（有中断）：BBR 与 Linux 最接近（1.09× / 0.92×）；Reno/CUBIC 只有 Linux 的约 65%，因为 K3 的慢启动只能靠丢包退出（无 HyStart）；K3-CUBIC 在有中断时是 K3-Reno 的 2 倍。`TransportFlowSpec.cc = reno | cubic | bbr`（CUBIC：RFC 8312 β=0.7 / W_cubic / fast convergence；BBR：STARTUP→DRAIN→PROBE_BW→PROBE_RTT、带宽 + RTprop 估计、pacing = gain × btl_bw、重传也 pacing），另有可选 `hystart=True`。同一切片还用 aioquic 1.10 回放了 QUIC（只有 reno/cubic）：前 2 s 吞吐 49.1（cubic）/ 42.2（reno）Mbps（无中断）、13.8 / 17.1 Mbps（0.25 s 中断），K3-QUIC 为 53.9 / 37.0 与 21.4 / 20.6 Mbps（L4/K3 = 0.91 / 1.14 / 0.65 / 0.83）；aioquic 在整窗丢包后恢复较慢。第二个 QUIC 实现 quiche（Rust；cubic/bbr/reno，HyStart++ 默认开，整形方向镜像到服务器→客户端）下载 24 MiB 的无中断平均吞吐为 bbr 47.0 / reno 46.1 / cubic 27.2 Mbps（`--disable-hystart` 时 46.6），有中断 43.1 / 42.2 / 22.6 Mbps；K3-QUIC 的 BBR 与 quiche 相差 0.89–0.97×。同方向（quiche POST 上传：客户端发送，沿切片路径 hop0→hop6；给 quiche apps 打小补丁让 200 等请求体完成）下 24 MiB 上传无中断 4.3–4.8 s（bbr 47.2 / reno 45.1 / cubic 41.9 Mbps）、有中断 5.2–6.6 s（38.9 / 33.1 / 30.6 Mbps）；K3-QUIC-BBR 与 quiche-BBR 为 0.88–0.89×。
- **经典 IGP 参照（P2）。** `ospf_like`（OSPF 代价 = 参考带宽 / 接口带宽，参考 100 Gbps）在每条活跃边上代价都是 1（S1 6,494/6,494、S5 100k 400,158/400,158、S6 TLE 39,486/39,486）→ 退化成最少跳：与 `hop_count` 跳数相同（10.23 / 42.0 / 15.7），但缺时延平局打破，时延与 `max_util` 更高；`rip_like`（纯跳数 + RIP 的 15 跳上限）在 10.5 % / 84.9 % / 49.7 % 的需求上超过 15 跳——RIP 在 LEO 规模上不可用。结果：`P2/results_beta/igp_like/`。
- **参数化链路预算（P1，κ）。** `leo_sim/link_budget.py` 用可配置的 FSPL + 孔径增益 + 噪声 + Shannon + 余量 + 硬件上限链路取代两档速率曲线，`isl.rate_model: link_budget` 即可切换（默认仍是实测档位）。默认参数（1550 nm、0.5 W、0.10 m 孔径、效率 0.5、12.5 GHz、噪声系数 5 dB、余量 3 dB、上限 200 Gbps）：500 km → 191.4、1,000 → 166.4、2,000 → 141.4、5,400 → 105.6、8,000 → 91.5 Gbps；`max_range(100 Gbps) = 6,313 km`。在 S1 切片上交叉检查：ISL 跳距 196–985 km、GS 链路 294–663 km；默认参数下除 985 km 的 ISL 跳（166.9 vs 200 Gbps）外都高于配置容量——默认预算偏“理想光学链路”乐观侧，配置的 200/100 Gbps 档位更保守。
- **ECMP 与 15 s 亚 epoch（P2，κ）。** `ecmp`（时延权）与 `ecmp_hop`（跳数权）通过 `RoutingSolution.splits` 把需求等分到所有等代价下一跳；S1 上时延 ECMP 有 **0 / 380** 个 OD 存在并列，与 SP 完全相同（12.19 跳 / 38.28 ms）；跳数 ECMP 有 **88 / 380（23%）** 个 OD 分流（10.23 跳 / 43.42 ms / max_util 1.007，SP 为 0.443）——即最短时延 ECMP 在 LEO ISL 上基本不分流（几何时延连续），等跳 ECMP 会分流但时延更高。路由周期从 60 s 降到 15 s 对性能几乎无影响（S1 SP 38.26 vs 37.54 ms，S6 SP 40.63 vs 40.58 ms），算路耗时增长 1.3–2.7×（S1 0.74→1.99 s；S6 11.25→15.47 s）——亚 epoch 重配置的代价在控制面，而控制面不在本模型内。
- **实测校准（P3，κ）。** K3 `s1_maxdemand` 为 7 跳“弯管”路径，单向传播 18.10 ms → 传播下限 RTT 36.19 ms（K3 实测 RTT p50 36.79–44.17 ms，各 cc）。对照公开 Starlink 实测：WetLinks（TMA 2024）弯管均值 RTT 31.08 ms（Osnabrück）/ 34.56 ms（Enschede）→ 模型 1.05–1.18×；全程 RTT 61.52 / 63.53 ms → 模型 0.57–0.60×（模型不含 PoP/骨干）；Mohan 等（WWW 2024）弯管 35–50 ms → 模型落在区间内（1.03–1.05×），中位 50 ± 16.28 ms；Bülo 等（ICC 2024）中位 40–50 ms → 0.91–0.92×。吞吐**不可比**（`cap_scale` 1e-3，用户接入链路 100–240 Mbps 不在切片内）。数据：`P3/data/measurements_reference.csv`；结果：`P3/results_calibration/`。
- **RTO/PTO 细节很重要。** TCP-SACK 恢复按 RFC 6675 风格清空 scoreboard 后顺序慢启动；QUIC 的 PTO 上限（`pto_max_interval_s`）在探测频率与开销间权衡——两者都有测试覆盖。

---

## 扩展平台

- **新增 ISL 路由协议** → 在 `P2/leo_p2/routing.py` 写 `route_xxx(graph, flow_set, weight) -> RoutingSolution`，在 `compute_routes` 注册、加测试、运行。示例协议（`hop_count`，最少跳 + 时延 tie-break）与分步指南见 [`P2/docs/如何仿真一个新的星间路由协议.md`](P2/docs/如何仿真一个新的星间路由协议.md)。S1 上 `sp` 平均 12.19 跳 / 38.28 ms，`hop_count` 为 10.23 跳 / 41.93 ms——一个直观的“跳数 vs 时延 vs 利用率”权衡。
- **新增传输行为** → 在 `P3/leo_p3/transport_engine.py` 的 `try_send_all` / `on_ack_*` / `on_delivery` / `on_timer` 分支实现；`dtn` 是无反馈协议的模板。
- **新增场景/切片** → 在 `P1/configs`、`P2/configs` 加 YAML；`leo_p3.slice_builder.build_slice_spec` / `build_multipath_spec`；接触间隙可来自任意 P1 `*_contacts.csv`（`P1 edge = 有向 ISL id // 2`）。

---

## 平台定位与边界：LEO-Sim 是什么、不是什么

LEO-Sim 是一个**单机、多保真模拟器**，只回答一类问题：*真实 TLE 驱动的低轨巨型星座，在网络层和传输层表现如何？* 它**不是**通用网络仿真器。能回答与不能回答的问题：

| 问题 | 能否回答 | 在哪 |
|---|---|---|
| 真实 TLE 的拓扑、接触区间、删失、目录与选择器效应 | **能**——核心强项；方法学发现见 PB 论文 | P1、`papers/PB` |
| 大规模（10k → 50k → 100k）的**逐 epoch 路由策略**：跳数、时延、利用率、送达率、回退率、算路时间 | **能**——六个基线 + `hop_count` 示例 + `ospf_like`/`rip_like` 参照；SP 是神谕上界 | P2（`learn/` 第 5、10 章） |
| 切片级传输（CBR / TCP-SACK / QUIC / MPQUIC / DTN）、中断、相位、DTN 边界、CUBIC/BBR/HyStart、ISTN 指标 | **能**——K3，并用真栈回放校准（ι） | P3（α–ι） |
| 可复现、轻量、开源的制品（K3 纯标准库、100k 星一个 epoch 约 20 s（2 核）、确定性） | **能** | 全部 |
| OSPF/RIP 类协议的**控制面动力学**：hello/LSA 泛洪、SPF 定时器、收敛时间、瞬时环路、FIB 更新抖动、分布式一致性 | **不能**——不仿真；只能在 `state_summary` 里放粗略估算 | — |
| 路径内逐包路由 / 重收敛；亚 epoch 的时间尺度（如 15 s 重配置） | **部分能**——路由周期可降到 15 s（`--routing-epoch`，结果在 `P2/results_beta/subepoch/`）；逐包重收敛与控制面收敛不建模 | P2（κ） |
| ECMP / 多路径 | **能（静态）**——按等代价下一跳分流，时延权（`ecmp`）或跳数权（`ecmp_hop`），逐 OD `splits` | P2（`results_beta/ecmp/`） |
| 参数化链路预算（FSPL、孔径增益、噪声、Shannon、硬件上限 → 距离–速率曲线） | **能**——`leo_sim/link_budget.py`，`isl.rate_model: link_budget` | P1（κ） |
| RF/用户链路预算、Doppler、天气、能量/热、5G NTN 的 RAN | **不能** | — |
| 对照公开实测校准 | **初版**——K3 RTT 对照 WetLinks / Mohan / Bülo 的 Starlink 实测；吞吐不可比 | P3（`results_calibration/`） |

**为什么经典 IGP 不作为基线。** RIP、OSPF 是**控制面**协议；只看**度量**时它们在 LEO 的 ISL 上会退化：OSPF 默认接口代价（参考带宽 / 接口带宽，参考 100 Gbps）在本仓库的**每一条**活跃边上都是 1（ISL 100–200 Gbps、GS 馈电 80 Gbps）→ 退化为最少跳；RIP 的 15 跳上限在 S1、S5 100k、S6 TLE 上分别有 10.5 %、84.9 %、49.7 % 的需求超限。`ospf_like` / `rip_like` 插件只是用来证明这一点（结果在 `P2/results_beta/igp_like/`）；正式基线仍是 SP / SRv6 / LoadAware / HierLS / GeoGrid / CGR-lite。关于控制面行为（收敛、信令开销、环路自由）的主张需要消息级仿真器（如 ns-3）——LEO-Sim 在大规模路由计算与传输层上与它**互补**，不是替代。

**怎么读它的数字。** 输入可追溯（冻结的 TLE/SATCAT 快照 + manifest）、引擎确定性、每张表背后都有原始 JSON/CSV；不确定度只在有集成的地方给出（η 间隙集成、S1 需求集成）；L4 对照只给量级（每条件 1–3 次），不做显著性声明。方法见 `learn/` 第 8 章。

---

## 建模说明与限制

LEO-Sim 是**模拟**，不是仿真器（emulator）。已知边界（各阶段报告中有详细说明）：

- 模拟器内没有真实内核协议栈——传输层是切片级抽象（不与线上协议兼容）。外部 L4 回放已在 root 主机上对同一 slice 实际执行（见 ι）：iperf3（Linux TCP CUBIC/BBR/Reno）、aioquic 1.10（QUIC reno/cubic）与 quiche（QUIC cubic/bbr/reno；其下载方向为镜像的服务器→客户端）。
- 背景流量是流体，只有切片上的前景流是分组级。为在单机上把 BDP 控制到可算范围，传输实验对容量与背景同乘 `cap_scale`（例如 1e-3 → 57 Mbps 瓶颈、BDP 217 分组）；同一切片内的比较是相对的。
- 链路容量默认是配置速率；另有可选的参数化光学链路预算（FSPL、孔径增益、噪声、Shannon、实现余量、硬件上限），用 `isl.rate_model: link_budget` 切换。没有 RF/用户链路预算、Doppler、天气、能量/热模型，也没有 5G NTN 的 RAN。
- 已发表的表（α–ζ）大多是单次确定性运行；η 的间隙事件集成（bootstrap 95% CI）、路由侧的需求扰动集成（t 区间）与 κ 的公开 Starlink 实测校准是第一批不确定度/有效性检查。校准只覆盖一条切片的 RTT，是合理性检查而非拟合模型；吞吐在 `cap_scale` 下不可比。
- K3 切片内不建模路由重收敛；拓扑动态通过 K2 的 epoch 变化与 `LinkSpec.outages` 进入。
- **没有控制面。** 路由只按“逐 epoch 的路由计算策略”评估：OSPF/RIP 式的消息交换、SPF 定时器、收敛暂态、FIB 更新抖动、分布式状态都不仿真；`state_summary` 是唯一可以放控制面估算的地方。提供仅度量层的 IGP 参照（`ospf_like` / `rip_like`），见“平台定位与边界”。

**路线图。** 控制面代价模型（FIB 规模、泛洪量、陈旧路由实验；15 s epoch 已可用）→ 接触计划 / CGR-TEG 路由 → 拥塞感知多路径（带 `splits` 的 LoadAware）→ Doppler / RF / 天气与拟合式链路预算标定 → `CITATION.cff`。

---

## 文档

| 文档 | 内容 |
|---|---|
| [`learn/`](learn/README.md) | 初学者学习区（中文）：10 章正文、11 个 Lab、术语表——刚接触 LEO 从这里开始 |
| [`用户手册.md`](用户手册.md) | 全系统使用手册：环境、P1/P2/P3 用法、参数、结果字段、FAQ、扩展指南 |
| [`P3/docs/`](P3/docs/) | 九份阶段报告：[`P3_阶段报告.md`](P3/docs/P3_阶段报告.md)（α）、[`P3_beta_阶段报告.md`](P3/docs/P3_beta_阶段报告.md)、[`P3_gamma_阶段报告.md`](P3/docs/P3_gamma_阶段报告.md)、[`P3_delta_阶段报告.md`](P3/docs/P3_delta_阶段报告.md)、[`P3_epsilon_阶段报告.md`](P3/docs/P3_epsilon_阶段报告.md)、[`P3_zeta_阶段报告.md`](P3/docs/P3_zeta_阶段报告.md)、[`P3_eta_阶段报告.md`](P3/docs/P3_eta_阶段报告.md)、[`P3_theta_阶段报告.md`](P3/docs/P3_theta_阶段报告.md)、[`P3_iota_阶段报告.md`](P3/docs/P3_iota_阶段报告.md) |
| [`P2/docs/`](P2/docs/) | [`P2_阶段报告.md`](P2/docs/P2_阶段报告.md)、[`P2_beta_阶段报告.md`](P2/docs/P2_beta_阶段报告.md)、[`如何仿真一个新的星间路由协议.md`](P2/docs/如何仿真一个新的星间路由协议.md) |
| [`LEO仿真系统设计目标与用户需求_调研.md`](LEO仿真系统设计目标与用户需求_调研.md) | 文献与标准调研：6 类用户、12 条设计目标 G1–G12、与 Hypatia / StarryNet / xeoverse / RHONE / LEOCraft / StarPerf 的能力矩阵、差距分析（20 条出处） |
| `P1/README.md`、`P2/README.md`、`P3/README.md` | 各层 README，含命令与结果摘要 |

文档以中文为主；代码、注释、README 的英文版为英文。

---

## 论文与数据

- **Huang, J.** *Baseline, Censoring, and Horizon Effects in TLE-Driven Optical ISL Topology Simulations: A Methodological Case Study.* 已投稿 *International Journal of Satellite Communications and Networking*（Wiley），2026。
- 冻结的数据与代码归档（完整 10,532 颗卫星目录）：**DOI [10.5281/zenodo.25509369](https://doi.org/10.5281/zenodo.25509369)**

如果使用 LEO-Sim，请引用本仓库与上面的论文：

```bibtex
@misc{huang2026leosim,
  title  = {LEO-Sim: a single-machine, multi-fidelity simulator for LEO mega-constellation networks},
  author = {Huang, Junfei},
  year   = {2026},
  howpublished = {\url{https://github.com/bytebit/leo-sim}}
}
```

---

## 许可证与致谢

- **许可证：** MIT —— 见 [`LICENSE`](LICENSE)。
- **数据：** TLE 与 SATCAT 快照来自 CelesTrak（公开数据）；为可复现性保留了带 SHA-256 清单的冻结副本。
- **说明：** 开发与文档过程中使用了 AI 编程助手；仓库所有者已审阅全部内容并对其负责。

---

来自 huangjunfei@北京邮电大学
