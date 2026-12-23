# LEO-Sim · P2-alpha：流级引擎与路由基线

> 对应主方案《低轨卫星互联网大规模模拟系统方案》v1.1 的 P2 阶段（W9–W16）  
> 版本：0.2.0-p2alpha｜日期：2026-12-21｜运行环境：2 核 Intel Core 5 220H / 3.8 GB RAM（保守结果）

P2-alpha 把 P1 的轨道/拓扑底座接到“网络层”：在组合的“卫星 + 活跃地面站”图上，以流级流体队列运行多路由周期仿真，支持 5 个路由基线、故障注入与多场景对比。**这是 P2 的第一增量，不是 P2 全部**；与完整 P2 计划的差距见第 6 节。

> **P2-beta（2026-12-22 增量）**：共享 GS 容量、容量感知 IPF OD 矩阵、LoadAware 阻尼、CGR-lite、整星故障已实现；beta 结果和边界见 `docs/P2_beta_阶段报告.md`，运行产物在 `results_beta/`；alpha 结果保留在 `results/`。
>
> **2026-12-23 增量（面向运营商优先补齐）**：① 路由周期可降到 15 s（`--routing-epoch 15`，亚 epoch 重算，`results_beta/subepoch/`）；④ 新增 `ecmp` / `ecmp_hop` 多路径插件（`RoutingSolution.splits`，按下一跳等概率分流，`results_beta/ecmp/`）。链路预算（P1 `link_budget.py`）与实测校准（P3 `results_calibration/`）见各自 README/报告。

---

## 1. 快速开始

```bash
cd P2
pip install --break-system-packages -r requirements.txt   # 复用 P1 环境 + pandas/numpy/matplotlib/sgp4/pytest
python3 -m pytest -q                                     # 12 个测试（含 beta 增量、示例协议 hop_count、IGP 参照 rip_like/ospf_like、ECMP 分流、load_aware_ecmp、故障掩码）

# 单场景、单协议
python3 -m leo_p2.cli run --config configs/s4_50k_flow.yaml --protocol sp --outdir results/s4_50k/sp

# 小场景全协议对比（S1 约 5 秒）
python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --outdir results/s1_compare

# 聚合所有场景 → comparison_all.csv + 图 + 看板
PYTHONPATH=. python3 scripts/aggregate_p2.py
```

**看板**：`results/viz/index.html`  
**总表**：`results/comparison_all.csv`  
**阶段报告**：`docs/P2_阶段报告.md`　**接入新路由协议指南**：`docs/如何仿真一个新的星间路由协议.md`

常用覆盖参数（不改 YAML 即可做敏感性）：

```bash
python3 -m leo_p2.cli run --config configs/s4_50k_flow.yaml --protocol load_aware \
  --n-flows 10000 --load-fraction 0.8 --active-gs 30 --duration 600 --routing-epoch 120 --queue-dt 5
```

`--config` 里的 `base_scenario` 指向 `../P1/configs/*.yaml`；P2 通过 `leo_p2/p1bridge.py` 直接 import P1 的 `leo_sim` 包，不复制 P1 代码。

---

## 2. 目录结构

```text
P2/
├── README.md
├── requirements.txt
├── pyproject.toml
├── leo_p2/
│   ├── p1bridge.py     # 复用 ../P1/leo_sim 的 config/topology/geometry
│   ├── config.py       # P2 场景 YAML = P1 base_scenario + flow/traffic/routing 覆盖
│   ├── traffic.py      # 确定性 OD 需求矩阵 + 流生成（uniform/gravity/hotspot）
│   ├── graph.py        # 每路由周期的组合图：活跃 ISL + 活跃地面站逻辑馈电链路
│   ├── routing.py      # SP / SRv6 / LoadAware / HierLS / GeoGrid + 路径校验
│   ├── flow_engine.py  # 多周期流体队列、指标采样、故障调度、结果输出
│   ├── cli.py          # run / compare
│   └── __init__.py
├── configs/
│   ├── s1_flow.yaml            # S1 1,584 星 / 20 活跃 GS / 1,000 流 / 600 s / 60 s 路由周期
│   ├── s4_50k_flow.yaml        # S4 50,000 星 / 30 活跃 GS / 10,000 流 / 600 s / 120 s 周期（硬目标）
│   ├── s5_100k_flow.yaml       # S5 100,000 星 / 20 活跃 GS / 10,000 流 / 600 s（压力包络）
│   ├── s6_tle_flow.yaml        # S6 真实 TLE 5,952 星 / 30 活跃 GS / 2,000 流 / 600 s
│   └── s4_50k_failure.yaml     # 同 S4 + 240–360 s 随机 20 条 ISL 中断
├── tests/                      # 12 个 pytest（流量、图与路径、流级引擎、故障、beta 新增、示例 hop_count、IGP 参照、ECMP、load_aware_ecmp、故障掩码）
├── scripts/
│   ├── aggregate_p2.py         # 汇总 + 图 + HTML 看板
│   └── run_p2_alpha.sh         # 一键复现 P2-alpha 结果
├── results/                    # 各协议 summary/steps/epochs、comparison_all.*、viz/
└── docs/
    ├── P2_阶段报告.md
    ├── P2_beta_阶段报告.md
    └── 如何仿真一个新的星间路由协议.md
```

---

## 3. 模型与实现要点

### 3.1 组合图（卫星 + 地面站）

每个路由周期 `t_ep` 构建一张 `EpochGraph`：

- 节点：`n_sats` 颗卫星 + `K` 个活跃地面站节点（地面站节点同时作为源/宿与“壳层桥接点”）。
- ISL 有向边：来自 P1 `world.engine.isl_state(t)`；每条无向候选边展开为两条有向边（`2e` / `2e+1`），容量取 P1 速率档位（200/100 Gbps 或 0），时延为 P1 传播时延；不可用边不进入邻接表。
- 地面站逻辑馈电边：每个活跃 GS 选最多 `gs_links_per_gs`（默认 4）条边，**每条边来自不同可见壳层**（按 GS 序号轮转选择连续壳层窗口，使 20 个壳层都能被覆盖并相互桥接），每壳层取最高仰角卫星。单壳层（S1/TLE）退化为“同壳层最高仰角最多 4 颗”。
- 容量口径：**P2-alpha 每条逻辑馈电边容量 = `feeder_capacity_gbps × antennas` = 80 Gbps**；未强制 GS 节点总容量共享（多条逻辑边各自 80 Gbps），这是已知简化（P2-beta 修）。
- 地面站节点可在多条馈电边之间零成本转接，从而让多壳层星座通过网关互联（对应 P1 的 `gateway_bridge` 策略）。

### 3.2 流级流体队列

对每个采样步 `dt`（`queue_dt_s`，S1=1 s、S4/S5=5 s、S6=2 s）：

```text
q_e ← q_e + load_e · dt
overflow_e = max(0, q_e − cap_e·dt − B_e)
q_e ← clip(q_e − cap_e·dt, 0, B_e)
B_e = buffer_bdp_multiplier · cap_e · delay_e
delay_e = base_delay_e + q_e / cap_e
loss_e = overflow_e / (load_e · dt)          # 路径丢包 = 1 − Π(1 − loss_e)
```

- 所有 OD 对的速率在同一路由周期内固定（聚合 CBR 流）；路径固定；队列状态跨周期保留。
- 指标每 `metric_step_s` 采样：时延（按需求加权均值 + OD 级 p50/p95/p99）、丢包概率（OD 加权）、吞吐、最大/平均链路利用率、>90% 利用率边数、队列 MB、丢包速率。
- `delivery_ratio = 1 − mean(loss_prob)`（按时间采样平均）；`edge_overflow_gb_sum` 是各边溢出总和（多跳重复计，不能当端到端丢包）。
- 流：`n_flows` 条流按 OD 权重分配到 `K(K−1)` 个有序 OD 对（每对至少 1 条，其余按多项分布）；每条流速率 = 该 OD 总需求 / 流数；总需求 = `load_fraction × Σ(active GS feeder_capacity × antennas)`。
- 活跃 GS 选择：小场景（≤20k 星）检查所有路由周期时刻的可见性，避免中途失联；50k/100k 只检查首尾时刻（多壳层含极轨，覆盖稳定），以控制启动耗时。

### 3.3 路由插件（alpha 集）

| 协议名 | 机制 | 状态/说明 |
|---|---|---|
| `sp` | 组合图上的快照最短时延 Dijkstra（每源一次 SPT，按 OD 重建路径） | 作为上界/基线；控制面集中式计算，不计星上泛洪 |
| `srv6` | 与 `sp` 相同路径，额外核算 SRv6 风格头部：`40 B IPv6 + 8 B SRH + 16 B/段` | 仅头部开销不同，流级路径与 SP 相同（如实标注） |
| `load_aware` | 边权 = 传播时延 + `congestion_scale_ms × congestion_weight × util_prev²`（上一周期负载利用率） | 第一周期等价 SP；无滞回/无 ECMP，100k 下出现“震荡式绕路”，见报告 |
| `hierls` | 两级枢纽/区域：Walker 按 `(shell, plane // planes_per_area)` 划区（S4/S5 为 100/200 区），TLE 按 6×6 经纬网格（36 区）；区内以枢纽为根建局部最短路树；区域图 = 区域枢纽 + GS 节点；跨区边取相邻区最优边界 ISL；GS 经“馈电边 + 区内树”接入 | 每星仅存“到枢纽的父指针/距离”，区域图约 130/220 节点；不可达时回退 SP 并计入 `fallback_fraction` |
| `geogrid` | 组合图上朝目的 GS 的 ECEF 距离贪心转发（访问集合防环，最多 128 步），失败回退 SP | 多壳层网关桥接下贪心常失败，`fallback_fraction` 高（S4 84%），如实报告 |
| `cgr_lite` | SP + 一 epoch 接触前瞻：当前活跃但下一 epoch 不再活跃的 ISL 边加 `cgr_outage_penalty_ms=25 ms`（beta） | 非完整 CGR/TEG；S1 与 SP 相同，S6 TLE 40.29 ms / 23.6 跳 |
| `hop_count`（示例） | 最少跳 + `1e-3·delay_ms` 平局打破（接入新协议的模板，见 `docs/如何仿真一个新的星间路由协议.md`） | S1 10.23 跳 / 41.93 ms；S5 42.0 跳 / 105.6 ms（delivery 0.181） |
| `ospf_like`（参照） | OSPF 默认接口代价 `max(1, floor(ref/带宽))`，`ref=100 Gbps` → 所有活跃边 cost=1 → 退化成最少跳（无时延平局打破） | 不是控制面仿真：S1 10.23 跳 / 43.28 ms / max_util 1.024（同 `hop_count` 跳数、时延更高） |
| `rip_like`（参照） | 纯跳数（RIP 度量）+ 15 跳上限**只计数**（超限 OD 的占比写入 `state_summary`） | 14/15 跳上限在 LEO 不可用：S1 10.5% / S5 84.9% / S6 49.7% 的需求超 15 跳；与 `ospf_like` 路径相同 |
| `ecmp` | 按**时延**的最短路径多路径：每目的反向 Dijkstra 得距离，再从源按距离递减拓扑序把概率 1 等分到所有满足 `dist[v]+w=dist[u]` 的下一跳；`splits[(sk,dk)]` 给出边级分流比例，主路径仍写入 `paths` | 等代价时延平局才会分流。S1 380 个 OD 中 **0 个**存在时延并列 → 与 `sp` 完全相同（12.19 跳 / 38.28 ms），如实报告 |
| `ecmp_hop` | 同上，但权重 = 跳数（1/边） | S1 380 个 OD 中 **88 个（23%）** 有多条等跳下一跳：10.23 跳 / 43.42 ms / max_util 1.007（比 `sp` 更平衡但时延更高） |

**关于 RIP / OSPF 的对照**：二者是**控制面协议**（hello、LSA 泛洪、定时器、收敛、环路避免），本平台不模拟控制面；只看度量时，RIP = 最少跳 + 15 跳上限、OSPF 默认 cost = 参考带宽/带宽 → 在本仓库 100–200 Gbps 的 ISL 上恒为 1 → 两者都退化为**最少跳**（详见 `results_beta/igp_like/` 与 learn 第 5 章 §5.4 ⑦）。所以正式基线仍是 `sp/srv6/load_aware/hierls/geogrid/cgr_lite`，rip_like / ospf_like 只作“经典 IGP 度量”的参照行。

路径正确性：`routing.validate_path` 校验每条路径的边连续性、边活跃性与起止节点；测试覆盖 5 个协议。

### 3.4 故障注入

`failures` 列表支持：`t_start_s`、`duration_s`、`edge_indices`（精确边）或 `n_random_edges` + `seed`。故障边在对应路由周期的 `build_epoch_graph` 中置为不可用；`sp`/`load_aware` 等按周期重算；`epochs.csv` 记录 `failed_edges` 与故障时的路径/丢包/利用率。S4 故障样例：t=240–360 s 随机 20/100k 条 ISL 中断（见报告：影响可忽略，说明需要“热点边/整星失效”场景）。

---

## 4. 本机实测结果（P2-alpha，2 核 / 3.8 GB）

| 场景 | 协议 | 跳数 | 回退比例 | 平均时延 | 丢包概率 | 交付率 | 最大利用率 | 计算耗时* |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| S1 1,584 星 / 1,000 流 / 0.5 负载 | sp | 12.0 | 0 | 37.5 ms | 0% | 100% | 0.47 | 0.8 s |
| | load_aware | 12.0 | 0 | 37.5 ms | 0% | 100% | 0.47 | 0.7 s |
| | hierls | 22.3 | 0 | 73.6 ms | 0% | 100% | 0.75 | 0.5 s |
| | geogrid | 17.2 | 0.05% | 59.0 ms | 0% | 100% | 0.50 | 0.6 s |
| | srv6 | 12.0 | 0 | 37.5 ms | 0% | 100% | 0.47 | 0.7 s |
| **S4 50k / 10k 流 / 0.8 负载 / 600 s** | **sp** | 32.9 | 0 | 70.6 ms | 17.7% | 82.3% | 2.01 | 14.4 s |
| | load_aware | 33.4 | 0 | 71.5 ms | 16.2% | 83.8% | 1.91 | 14.0 s |
| | hierls | 89.7 | 0 | 188.7 ms | 32.3% | 67.7% | 2.06 | 3.4 s |
| | geogrid | 35.0 | 84.3% | 76.4 ms | 16.4% | 83.6% | 2.01 | 18.9 s |
| | srv6 | 32.9 | 0 | 70.6 ms | 17.7% | 82.3% | 2.01 | 14.5 s |
| **S5 100k / 10k 流 / 0.8 负载 / 600 s** | **sp** | 46.8 | 0 | 87.7 ms | 17.1% | 82.9% | 1.60 | 21.3 s |
| | load_aware | 46.9 | 0 | 89.0 ms | 20.1% | 79.9% | 1.51 | 21.0 s |
| | hierls | 106.6 | 0 | 207.5 ms | 30.0% | 70.0% | 2.02 | 7.3 s |
| **S6 真实 TLE 5,952 星 / 2,000 流 / 0.5 负载** | **sp** | 23.2 | 0 | 39.9 ms | 0% | 100% | 0.52 | 6.5 s |
| | hierls | 46.4 | 3.2% | 72.3 ms | 1.9% | 98.1% | 1.23 | 5.9 s |

\* 计算耗时是引擎统计的 `compute_time_s`（不含启动/导入），整机墙钟约 15 s/协议（S4）与 22 s/协议（S5 SP/LA）；S5 `hierls` 约 8 s。  
完整数据见 `results/comparison_all.csv`。S4 5 个协议、S5 3 个协议、S6 2 个协议、S1 5 个协议已跑；S5 的 `geogrid`/`srv6` 未跑（P2-beta 补）。

**关键观察**

1. **S4 瓶颈是地面站桥接**：所有协议 `bottleneck_kind_mode = gs`，瓶颈负载约 126 Gbps / 容量 80 Gbps，最大利用率约 1.9–2.1；在 0.8 负载下，SP 的交付率 82.3%，而 `load_aware` 小幅提升到 83.8%（丢包 17.7%→16.2%），跳数只增加 0.5；说明温和的拥塞惩罚能减损，但无法突破网关桥接容量瓶颈。
2. **HierLS 的“状态换路径长度”代价明显**：区域图仅 130 节点、局部树每星 O(1) 状态，计算耗时仅 3.4 s（S4）和 7.3 s（S5），但平均跳数 89.7/106.6，交付率降到 67.7%/70.0%。瓶颈仍是同一批 GS 桥接边，且枢纽绕行放大了时延；后续需要更好的枢纽/区域划分与“拥塞感知区域代价”。
3. **100k 下 LoadAware 反而变差**（交付率 82.9%→79.9%）：无滞回、无 ECMP 的逐周期全量重路由把流量从一条瓶颈赶到另一条，产生震荡；这是 P2-beta 要解决的核心问题（阻尼、增量分流、ECMP/多路径）。
4. **GeoGrid 在多壳层网关桥接下基本失效**：84.3% 的 OD 回退到 SP，其“较好”指标实际上是 SP 的结果；需要几何虚拟坐标 + 壳层/网关感知，才能作为真正的分布式基线。
5. **真实 TLE 路径更短、时延更低**：S6 真实 TLE 的 SP 平均 23.2 跳、39.9 ms、零丢包（0.5 负载、最大利用率 0.52）；HierLS 在 36 个经纬区域上仅 3.2% 回退，时延 72.3 ms。真实 TLE 拓扑对路由结论有实质影响。
6. **故障注入通道已打通但样例不敏感**：S4 随机断 20 条 ISL（240–360 s）后各周期均值与无故障几乎一致，说明随机 20/100k 条边远不足以命中热点路径；P2-beta 需按“路径使用频次/热点边/整星失效”生成故障场景。

---

## 5. 与 P2 计划的对应关系

| P2 计划项（W9–W16） | P2-alpha 状态 | 说明 |
|---|---|---|
| 流量生成（模型/流数/负载） | 完成 | uniform/gravity/hotspot；1k–10k 流；总需求按 GS 容量定义 |
| 流体队列流级引擎 | 完成 | 多周期、队列跨周期保留、时延/丢包/吞吐/利用率/队列指标 |
| 路由插件接口 | 完成 | 统一 `compute_routes` + `RoutingSolution`；5 个插件 |
| SP-Oracle | 完成 | 组合图 Dijkstra（每源 SPT） |
| SRv6 风格 | 完成（模型级） | 路径同 SP + 头部字节；无实际 SRH 封装/FRR |
| LoadAware | 完成（初版） | 上一周期利用率² 惩罚；无滞回/ECMP；100k 退化 |
| HierLS | 完成（初版） | 枢纽/区域两级 + 局部树 + 区域图；S4/S5/S6 均跑通 |
| GeoGrid | 完成（初版） | ECEF 贪心 + SP 回退；多壳层下回退高 |
| CGR-lite | **未实现** | 这是 P2-alpha 最大缺口；P2-beta 用接触计划/时变最短路实现 |
| 故障注入 | 完成（通道） | 随机/指定边中断；热点边/整星失效待补 |
| 指标与输出 | 完成 | CSV/JSON + 图 + 看板；每协议 steps/epochs/summary |
| S4 50k / 300–500 GS / 10k 流 / 600 s | **部分达成** | 50k 全量流级、10k 流、600 s 跑通；活跃 GS=30（非 300–500），见边界 |
| S5 100k 压力 | 部分达成 | 100k × 10k 流 × 600 s 的 SP/LoadAware/HierLS 跑通；非全量 500 GS、非全协议 |
| E1/E2 初版结果 | 部分 | S1/S4/S5/S6 对比已产出；E1 拓扑统计沿用 P1；系统敏感性扫描未做 |
| 可复现/测试 | 完成（alpha） | 12 个 pytest；一键脚本；CSV/JSON/图 |

---

### 5.1 2026-12-23 增量：ECMP 多路径与 15 s 亚 epoch

**ECMP（`results_beta/ecmp/s1/`）**：`route_ecmp` 对每个目的做一次反向 Dijkstra，再从源按 `dist` 递减顺序把概率 `1` 对半（`1/k`）分给满足 `dist[v] + w = dist[u]` 的全部下一跳，结果写入 `RoutingSolution.splits[(sk,dk)] = {eid: share}`；`flow_engine` 计算边负载时按 `share × 需求` 累加（不再是整条路径叠加），`paths` 保留主路径供下游使用。S1（380 个 OD）：

| 协议 | 平均跳数 | 平均时延 ms | max_util | 有多下一跳的 OD |
|---|---:|---:|---:|---:|
| `sp` | 12.19 | 38.28 | 0.443 | — |
| `hop_count` | 10.23 | 41.93 | 0.503 | — |
| `ecmp`（时延权） | 12.19 | 38.28 | 0.443 | **0 / 380**（无时延并列 → 退化为 SP） |
| `ecmp_hop`（跳数权） | 10.23 | 43.42 | 1.007 | **88 / 380（23%）** |

结论：本仓库的 ISL 时延由几何唯一决定，连续值几乎不会并列，**按最短路权重的 ECMP 在 LEO 基本不分流**；等跳 ECMP 才会分流（23% 的 OD），代价是时延上升（41.9→43.4 ms）且流量被摊到更多边上（max_util 1.007）。若要在运营商场景看到真正的多路径收益，需要配合“显式多路径 + 拥塞感知权重”（LoadAware 的 `splits` 版本），这是下一步。

**亚 epoch 重算（`results_beta/subepoch/`，`--routing-epoch 15`）**：

| 切片 | 周期 | 路由 epoch 数 | 平均跳数 | 平均时延 ms | max_util | 计算耗时 s |
|---|---:|---:|---:|---:|---:|---:|
| S1 1,584 星 / 380 OD | 60 s（`results/s1_compare`） | 10 | 12.01 | 37.54 | 0.469 | 0.74 |
| S1 同上 | 15 s（`s1_epoch15`，6 协议） | 40 | 12.24 | 38.26 | 0.443 | 1.99 |
| S6 真实 TLE 10,532 星 / 120 s 窗 / 870 OD | 60 s（`s6_120_epoch60`） | 2 | 27.45 | 40.58 | 0.393 | 11.25 |
| S6 同上 | 15 s（`s6_120_epoch15`） | 8 | 27.63 | 40.63 | 0.430 | 15.47 |

结论：15 s 周期下指标几乎不变（S1 时延 +0.7 ms，S6 +0.05 ms），代价是路由计算量 ×4（S1 0.74→1.99 s、S6 11.25→15.47 s）。这说明 LEO 拓扑在 15 s 尺度上“变化有限”，若做星上周期性重路由/切星，开销主要来自控制面而非路径质量；`cgr_lite` 在 S6 15 s 下 27.68 跳 / 40.67 ms / 18.94 s，与 SP 接近。复现：`python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --routing-epoch 15 --protocols sp,load_aware,hierls,geogrid,cgr_lite,srv6 --outdir results_beta/subepoch/s1_epoch15`，再 `python3 scripts/aggregate_subepoch.py`；S6 用 `configs/s6_full_tle_flow.yaml` 加 `--duration 120`。

---

### 5.2 路由周期扫描（15/30/60/120 s；`scripts/epoch_sweep.py`）

在 §5.1 的 15 s 结果上补了 30 s 与 120 s 两个周期点（S1 6 协议；S6 完整 TLE `sp`、`cgr_lite`），合并后的 `results_beta/subepoch/epoch_sweep.csv`（31 行）与图 `epoch_sweep.png`：

| 场景 | 协议 | 15 s | 30 s | 60 s | 120 s |
|---|---|---:|---:|---:|---:|
| S1（600 s 窗） | sp 算路 s | 1.987 | 1.153 | 0.758 | 0.511 |
| S1 | sp 时延 ms | 38.263 | 38.253 | 37.539 | 38.196 |
| S1 | hierls 算路 s / 时延 ms | 1.170 / 74.923 | 0.778 / 74.763 | 0.542 / 73.569 | 0.424 / 73.740 |
| S1 | geogrid 算路 s / 时延 ms | 1.596 / 59.949 | 0.889 / 59.715 | 0.630 / 58.974 | 0.485 / 58.591 |
| S6 完整 TLE（120 s 窗） | sp 算路 s | 15.470 | 13.428 | 11.252 | 12.601 |
| S6 | sp 时延 ms | 40.625 | 40.603 | 40.580 | 40.545 |
| S6 | cgr_lite 算路 s / 时延 ms | 18.943 / 40.673 | 13.639 / 40.673 | 11.383 / 40.601 | 12.762 / 40.552 |

读法：S1 算路时间对路由次数近似线性（SP 约 0.32 s 固定 + 0.042 s/epoch；HierLS 0.021 s/epoch，约一半）；S6 的 11–15 s 被固定开销（世界/图构建 + 第 1 个 epoch，约 11 s）主导，边际约 0.5 s/epoch（cgr_lite 约 1.0）。所有周期下时延极差 < 2%（S1 SP 37.54–38.26 ms，S6 SP 0.2%），`max_util` S1 在 0.443–0.469（SP）、0.679–0.775（HierLS）之间。结论与 §5.1 一致：路由周期主要影响算路成本，不影响路径质量；亚 epoch 的真正代价在未建模的控制面。

---

### 5.3 2026-12-23 晚：PC 投稿前补充实验

- **故障掩码 bug 修复**：`flow_engine` 传给 `build_epoch_graph` 的是布尔掩码，旧代码按“下标”解释（只焊掉第 0、1 条边），此前“随机 20 边无影响”的结论不能引用；现 `build_epoch_graph` 同时接受掩码与下标列表。
- **S3 10k**（`configs/s3_10k_flow.yaml`，10 壳层×10 面×100 星）：`results_beta/s3_10k/load{0.2,0.5,0.8}/`；SP 交付 1.000/0.978/0.677、时延 58.4/59.1/65.0 ms。
- **S4/S5 CI**（`scripts/ci_ensemble_scale.py`，5 次需求扰动，**全部六协议**；`--load-fraction` 支持分负载）：S4 交付 SP 0.2114±0.0054 / LA 0.2181±0.0059 / HierLS 0.2670±0.0057 / GeoGrid 0.2113±0.0049；S5 0.1914±0.0047 / 0.1914±0.0045 / 0.2240±0.0051 / 0.1940±0.0048；S3 三负载 × 6 协议 × 5 次在 `results_beta/s3_ci/`（0.8 负载 SP 0.6698±0.0103、HierLS 0.5542±0.0074）。
- **活跃 GS 子集**（`results_beta/gs_subset/`）：S1 10/20/46 GS → SP 时延 40.9/38.3/28.8 ms；S4 15/30/60 GS → 交付 0.270/0.210/0.155。
- **故障**（`scripts/failure_experiments.py`，`results_beta/failures/`）：S1 热点 top-5 ISL 边 → 40/380 路径改道、+0.03 ms、零丢包；整星 2 颗 +0.02 ms。S4（0.8 负载，SP，`failures/s4_load0.8/`）：热点 top-5 ISL 边（92–98 Gbps）→ 交付 0.21050→0.21049、+0.026 ms；整星/随机 20 边不变。
- **拥塞感知多路径 `load_aware_ecmp`**（`scripts/run_mlp_experiment.py`，`results_beta/mlp/`）：S1 13.0 跳/40.6–41.8 ms（变差）；S4 交付 0.213 vs SP 0.210 / LA 0.218、时延 88.1 ms。
- **控制面代价模型**（`scripts/control_plane_cost.py`，`results_beta/control_plane/cost_model.csv`）：SP FIB/节点 0.18–3.4；全球泛洪占容量 S4 0.44%、S5 2.67%（15 s 周期时 3.56%、21.3%）；HierLS 0.004–0.013%。

---

### 5.4 2026-12-24：PC 大修配套（评审回应）

- **记账消融**：`scripts/accounting_ablation.py` — S4 DSP：旧 0.823 → 共享 GS 0.213 → 共享+IPF 0.210。
- **控制面 v2**：`scripts/control_plane_cost.py` 重写（状态按 FIB 8 B / LSA 64 B 同口径：S4 3202 vs 38 kB/node、S5 6401 vs 45；泛洪分母改 ISL 总容量 <0.0002%，15 s 下 S5 仍 <0.001%）；旧表存 `control_plane/cost_model_v1_legacy.csv`。
- **epoch 重复计时 + 过载扫描**：`scripts/epoch_sweep_runs.py` → `results_beta/epoch_runs/`（S1 0.50+0.052·n_ep，S6 全目录 0.14+0.60·n_ep，R²≈0.999；S3 0.8 负载 6 协议 × 15–120 s）。
- **ECMP 并列统计**：`scripts/ecmp_tie_stats.py` → `results_beta/ecmp_ties/`（S1 10 + S3 5 + S6 10 个 epoch 全部 0 并列；最小正 gap 0.26–8.7 µs）。
- **LoadAware-ECMP 配对集成**：`s4_ci` 增第 7 个协议（5 次）：0.2142±0.0063，配对差 vs LA −0.0039±0.0005、时延 +8.73 ms → 负结果。

---

## 6. 已知边界与 P2-beta 待办

**模型边界（必须在论文/汇报中保留）**

1. **活跃 GS 子集**：S4 用 30/300、S5 用 20/500、S6 用 30/50 个 GS 承载流量；其余 GS 仍在 P1 拓扑中，但不参与 P2-alpha 流级图。10k 流集中在有限 OD 对（S4 870、S5 380、S6 870）。
2. **网关容量口径**：每条逻辑馈电边容量 80 Gbps（20×4），多壳层时每个 GS 最多 4 条逻辑边各自 80 Gbps，未强制“GS 节点总容量 ≤80 Gbps”和 ECMP；因此瓶颈分析以“逻辑边”为单位，S4/S5 瓶颈都落在 GS 边。
3. **路由周期离散**：S4/S5 每 120 s 才重算路由，S1/S6 每 60 s；周期内拓扑/地面站附着固定。真实 TLE 的接触区间为 600 s 窗口的静态 k-NN 边集，未在 P2 内做动态重分配。
4. **流量为恒定 CBR 聚合流**：流级不模拟 TCP/QUIC 速率自适应、切换丢包/乱序；传输层属于 P3。
5. **无控制面真实泛洪**：控制开销/收敛时延未在 L1 中逐消息模拟；`srv6` 只计头部字节；`hierls` 的区划/树状态规模已给出，但控制面字节率待 P2-beta 计入。
6. **GeoGrid/HierLS 是 alpha 版本**：GeoGrid 近 SP 回退；HierLS 枢纽固定为区内最小索引槽 0，未优化；两者都不能作为最终论文结论。
7. **故障场景**：仅验证随机 20 边中断的机制，未形成有统计意义的故障恢复实验；恢复时间 ≤100 ms 等 IETF 指标需要 P3/包级或更细控制面时间模型。
8. **无重复实验/置信区间**：当前每个配置单次运行、单种子；PC 论文需要 5–10 个配对种子、敏感性扫描。
9. **Python 实现**：Dijkstra 为纯 Python；50k 10k 流单协议约 15 s、100k 约 22 s（2 核），在 64 核/256 GB 上可并行多个协议/种子；尚未做多进程扫描。
10. **S5 100k 只跑 3 协议**：`geogrid`/`srv6` 在 100k 未跑；S4 外部验证（ns-3/解析）留 P3。

**P2-beta 优先清单**

1. 实现 **CGR-lite**：基于 P1 接触区间/时变最短路，支持计划中断与先建后断；补 E2/E3。
2. 修 **网关容量模型**：GS 节点共享容量（token bucket/虚拟队列）与 ECMP/多路径；让 S4/S5 瓶颈不再由单逻辑边口径主导。
3. 改进 **LoadAware**：阻尼/滞回、仅对拥塞边增量分流、ECMP 加权；目标在 S4/S5 同时降低丢包与震荡。
4. 改进 **HierLS/GeoGrid**：区域划分/枢纽选择优化；GeoGrid 用轨道坐标/壳层感知，降低 SP 回退。
5. 真正 **热点故障**：按路径使用频次选边、整星失效、区域突发；输出恢复时间/丢包。
6. **完整 E1/E2 扫描**：10k/50k/100k × 负载 0.2/0.5/0.8 × 3–5 个种子，多进程并行；当前已有 15 条正常场景记录 + 1 条故障场景，目标是补齐矩阵并给出置信区间。
7. **补文档/产物**：P2-beta 报告、每协议控制面开销模型、与论文 PC 的图表映射。

---

## 7. 结果文件索引

- `results/comparison_all.csv` / `.json`：16 条记录（15 条正常场景 + 1 条故障场景）。
- `results/s1_compare/`、`results/s4_50k/<proto>/`、`results/s5_100k/<proto>/`、`results/s6_tle/<proto>/`、`results/s4_50k_failure/sp/`：`*_summary.json`、`*_steps.csv`、`*_epochs.csv`、`od_table.csv`。
- `results/viz/index.html`：路由对比看板；`results/viz/S*_routing.png`、`S4_50k_timeseries.png`。
- 关键原始汇总：`results/s4_50k/sp/sp_summary.json`、`results/s5_100k/sp/sp_summary.json`、`results/s6_tle/sp/sp_summary.json`。
