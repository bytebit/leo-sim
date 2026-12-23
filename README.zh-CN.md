# LEO-Sim

**面向低轨巨型星座网络的单机、多保真模拟器。**

真实 TLE 拓扑与接触区间（P1）→ 流级路由（P2，*K2*）→ 分组级切片，含 CBR / TCP-SACK / QUIC / MPQUIC / DTN 抽象（P3，*K3*），并附带本地 Web 控制台。

> 研究原型 —— 2026 年 12 月，α–ι 增量。P1 12 项测试 · P2 8 项测试 · P3 38 项测试（全部通过）。

[English](README.md) | **简体中文**

---

## 刚接触 LEO？从 [`learn/`](learn/README.md) 开始

如果你是刚进入低轨卫星网络方向的同学，先读中文学习区 [`learn/`](learn/README.md)。它按模拟器使用的顺序，把本仓库涉及的每一个专业名词都从零讲清楚：

- **10 章正文** —— 轨道与开普勒、Walker 合成星座 · TLE 与 SGP4 · 坐标系、时间与可见性 · 激光星间链路与接触区间 · 图与路由 · OD 流量与流级仿真（K2）· **什么是 K3 切片**与分组传输（CBR/TCP/QUIC/MPQUIC/DTN、CUBIC/BBR/HyStart、L4 回放）· 统计口径与可复现 · 动手 Lab · **如何接入并测试一个新路由协议**
- **11 个 Lab** —— 可直接运行的命令：解剖一条 TLE、Walker vs TLE 拓扑、接触删失、硬件参数灵敏度、六种路由协议、注册新协议 `hop_count`、切片扫描、0.5 s 中断下的 TCP/QUIC/DTN、bootstrap 置信区间、读 iota 的 L4-vs-K3 对照、编写并测试自己的路由协议
- **[术语表](learn/术语表.md)** —— 约 160 个中英对照词条，一句话解释 + 章节出处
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
           CLI + HTTP 查询 API + 静态看板                       （leo_sim，12 项测试）
P2/        K2 流级引擎：6 种路由基线、流体队列、故障注入、
           P2-beta（共享 GS 容量、IPF 流量、CGR-lite）          （leo_p2，8 项测试）
P3/        K3 分组级切片引擎 + 传输抽象 + 实验（α 到 ι） + Web 控制台
           α（CBR）· β（TCP/QUIC/MPQUIC）· γ（中断/DTN/公平性）· δ（相位/参数）
           · ε/ζ（P1 接触间隙驱动，前缀与完整目录）
           · η（全目录间隙事件集成 + bootstrap 95% CI）· θ（ISTN 指标、L4 回放生成器）
           · ι（root 主机实测 L4 回放 vs K3；CUBIC/BBR 拥塞控制抽象）
                                                              （leo_p3，38 项测试）
learn/    初学者学习区（中文）：10 章正文、11 个 Lab、约 160 词术语表
P1/configs, P2/configs            场景 YAML（s0 smoke、s1 1.6k、s4 50k、s5 100k、s6 TLE 等）
P3/scripts                        可续跑的实验驱动（alpha … iota）
P3/leo_p3/webapp.py, webui.html   本地 Web 控制台
P3/docs/, P2/docs/                阶段报告与操作指南（中文）
用户手册.md                        全系统使用手册（中文）
LEO仿真系统设计目标与用户需求_调研.md   设计目标/用户需求调研（20 条出处）
README.md / README.zh-CN.md       英文 / 中文 README
```

---

## 快速开始

环境要求：**Python ≥ 3.10**。P1/P2 需要 `numpy pandas matplotlib PyYAML sgp4 pytest`；P3 与 P1 的 HTTP API 只用标准库。

```bash
git clone https://github.com/bytebit/leo-sim.git
cd leo-sim
python3 -m pip install -r P1/requirements.txt        # P2 使用同一组依赖

(cd P1 && python3 -m pytest -q)                      # 12 passed
(cd P2 && python3 -m pytest -q)                      # 8 passed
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

> P2、P3-beta、P3-epsilon 需要同级的 `../P1`（P2 直接 import `leo_sim`；P3 的实验驱动依赖 P2 轨迹与 P1 的 TLE 接触表）。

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

几个能体现“机制级结论”的数字：

- **逐字节的容量记账（α）。** 残差容量以下 CBR 探测流零丢包且时延=传播时延；超过后，drop-tail 的 goodput 平台可由“残差 × 突发时长 + 80 Mb 缓冲吸收”复算，误差 < 0.03%。
- **共享瓶颈下的传输（β）。** 在 1.5–3 s 的短传输中，pacing 后的 TCP/QUIC goodput 只有瓶颈的 30–61%：慢启动超调 → 减半 → 拥塞避免在流结束前爬不回 BDP；pacing × 缓冲深度的交互会让排序在两条切片间翻转；MPQUIC 聚合在 `s1_maxdemand` 上达到 0.068 Gbps（单路径 0.035）。
- **接触间隙主导结局（γ–ζ）。** 25–35 s 的接触间隙（来自 P1 TLE 接触表）下，TCP/QUIC 只能发出间隙前的数据、恢复缓慢（RTO 清空 scoreboard；QUIC 的 PTO 不缩窗，但延迟 ACK 会把 srtt 抬高）；DTN 在保管存储足够时 100% 送达、零丢包，代价是时延整体平移；CBR 丢失 74%。完整目录与仅前缀目录的结论还会再次反转（见 PB 论文）。
- **带置信区间的间隙集成（η）。** 18 个 OD 互不重复的接触间隙事件（15/25/35 s 各 6 个）：DTN 100% 送达（goodput = 50 Mbps 瓶颈、零丢包）；QUIC 100% 送达但平均重传率 42%、超时 27 次；TCP 有 16.7% 的事件送达 < 1（间隙后恢复未完成），重传率 34%。TCP/QUIC 的 goodput CI 完全重叠（0.0029–0.0051 Gbps）——差异在送达尾部、重传与超时上。
- **HyStart 补上差距（ι）。** `hystart=True`（延迟上升退出慢启动，默认关）之后 K3-CUBIC 为 53.8 Mbps（无中断）/ 38.0 Mbps（0.25 s 中断），Linux 是 56.8 / 33.8（L4/K3 = 1.05× / 0.89×），`queue_drops` 从 221 降到 67；K3-Reno 为 43.9 / 23.8 Mbps（1.29× / 1.54×）。`tc -s qdisc` 显示 Linux 无中断时 0 丢包、有中断只在中断跳丢 57/61/46 包——即 K3 无中断时的丢包是慢启动过冲，不是中断。
- **L4 回放 vs K3，以及 CUBIC/BBR 抽象（θ–ι）。** 生成的 7 跳回放（瓶颈 57.4 Mbps、RTT 36 ms、0.5 s 起 0.25 s 中断）在 root 主机上实测（AlmaLinux 8、内核 4.18、iperf3 3.5、`ss` cwnd 轨迹）。Linux TCP：无中断时 cubic/reno/bbr 发送 56.8/56.8/56.9 Mbps、0 重传；有中断时 33.8/36.7/39.7 Mbps。K3 新增的 `cc` 选项给出 36.0/36.9/52.3 Mbps（无中断）、24.6/12.2/43.2 Mbps（有中断）：BBR 与 Linux 最接近（1.09× / 0.92×）；Reno/CUBIC 只有 Linux 的约 65%，因为 K3 的慢启动只能靠丢包退出（无 HyStart）；K3-CUBIC 在有中断时是 K3-Reno 的 2 倍。`TransportFlowSpec.cc = reno | cubic | bbr`（CUBIC：RFC 8312 β=0.7 / W_cubic / fast convergence；BBR：STARTUP→DRAIN→PROBE_BW→PROBE_RTT、带宽 + RTprop 估计、pacing = gain × btl_bw、重传也 pacing），另有可选 `hystart=True`。同一切片还用 aioquic 1.10 回放了 QUIC（只有 reno/cubic）：前 2 s 吞吐 49.1（cubic）/ 42.2（reno）Mbps（无中断）、13.8 / 17.1 Mbps（0.25 s 中断），K3-QUIC 为 53.9 / 37.0 与 21.4 / 20.6 Mbps（L4/K3 = 0.91 / 1.14 / 0.65 / 0.83）；aioquic 在整窗丢包后恢复较慢。第二个 QUIC 实现 quiche（Rust；cubic/bbr/reno，HyStart++ 默认开，整形方向镜像到服务器→客户端）下载 24 MiB 的无中断平均吞吐为 bbr 47.0 / reno 46.1 / cubic 27.2 Mbps（`--disable-hystart` 时 46.6），有中断 43.1 / 42.2 / 22.6 Mbps；K3-QUIC 的 BBR 与 quiche 相差 0.89–0.97×。同方向（quiche POST 上传：客户端发送，沿切片路径 hop0→hop6；给 quiche apps 打小补丁让 200 等请求体完成）下 24 MiB 上传无中断 4.3–4.8 s（bbr 47.2 / reno 45.1 / cubic 41.9 Mbps）、有中断 5.2–6.6 s（38.9 / 33.1 / 30.6 Mbps）；K3-QUIC-BBR 与 quiche-BBR 为 0.88–0.89×。
- **RTO/PTO 细节很重要。** TCP-SACK 恢复按 RFC 6675 风格清空 scoreboard 后顺序慢启动；QUIC 的 PTO 上限（`pto_max_interval_s`）在探测频率与开销间权衡——两者都有测试覆盖。

---

## 扩展平台

- **新增 ISL 路由协议** → 在 `P2/leo_p2/routing.py` 写 `route_xxx(graph, flow_set, weight) -> RoutingSolution`，在 `compute_routes` 注册、加测试、运行。示例协议（`hop_count`，最少跳 + 时延 tie-break）与分步指南见 [`P2/docs/如何仿真一个新的星间路由协议.md`](P2/docs/如何仿真一个新的星间路由协议.md)。S1 上 `sp` 平均 12.19 跳 / 38.28 ms，`hop_count` 为 10.23 跳 / 41.93 ms——一个直观的“跳数 vs 时延 vs 利用率”权衡。
- **新增传输行为** → 在 `P3/leo_p3/transport_engine.py` 的 `try_send_all` / `on_ack_*` / `on_delivery` / `on_timer` 分支实现；`dtn` 是无反馈协议的模板。
- **新增场景/切片** → 在 `P1/configs`、`P2/configs` 加 YAML；`leo_p3.slice_builder.build_slice_spec` / `build_multipath_spec`；接触间隙可来自任意 P1 `*_contacts.csv`（`P1 edge = 有向 ISL id // 2`）。

---

## 建模说明与限制

LEO-Sim 是**模拟**，不是仿真器（emulator）。已知边界（各阶段报告中有详细说明）：

- 模拟器内没有真实内核协议栈——传输层是切片级抽象（不与线上协议兼容）。外部 L4 回放已在 root 主机上对同一 slice 实际执行（见 ι）：iperf3（Linux TCP CUBIC/BBR/Reno）、aioquic 1.10（QUIC reno/cubic）与 quiche（QUIC cubic/bbr/reno；其下载方向为镜像的服务器→客户端）。
- 背景流量是流体，只有切片上的前景流是分组级。为在单机上把 BDP 控制到可算范围，传输实验对容量与背景同乘 `cap_scale`（例如 1e-3 → 57 Mbps 瓶颈、BDP 217 分组）；同一切片内的比较是相对的。
- 链路容量是配置速率：没有 RF/SNR/Doppler/天气链路预算，没有能量/热模型，也没有 5G NTN 的 RAN。
- 已发表的表（α–ζ）大多是单次确定性运行；η 的间隙事件集成（bootstrap 95% CI）与路由侧的需求扰动集成（t 区间）是第一批不确定度量化。实测校准（Starlink / WetLinks）仍在路线图上。
- K3 切片内不建模路由重收敛；拓扑动态通过 K2 的 epoch 变化与 `LinkSpec.outages` 进入。

**路线图。** 把 L4 回放扩展到 QUIC（`quiche`），并在 K3 内补 HyStart（延迟型慢启动退出）——这是目前与 Linux 最大的差距 → 接触计划 / CGR-TEG 路由与 15 s 切换周期模型 → 链路预算/Doppler → 实测校准 → `CITATION.cff`。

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
