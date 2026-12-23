# P2-beta 阶段报告（2026-12-22）

> 对应 P2 计划（W9–W16）的 beta 增量。当前 beta-1 完成了共享网关容量、容量感知流量矩阵、LoadAware 阻尼、CGR-lite 和整星故障通道。**2026-12-22 晚补充**：S5 100k 与 S6 TLE 六协议已在最终代码上重跑（§4），并完成 S1 需求扰动集成（CI，§5）；多种子/多负载扫描仍待后续。
> 结果目录：`results_beta/`（alpha 结果保留在 `results/`，两者不可混用）。

## 1. 本增量代码变更

1. **网关共享容量（graph.py + flow_engine.py）**
   - 每条逻辑馈电边标称容量仍为 `feeder_capacity_gbps × antennas`（默认 80 Gbps）；
   - 每个路由周期在流级引擎中按 GS 的进出口两个方向分别执行共享容量约束：若某方向的总负载不超过 GS 总容量，则各逻辑边使用总容量；若超过，则按各逻辑边负载比例分配总容量（总容量之和 = GS 总容量）。
   - 修掉了 P2-alpha 中“4 条逻辑边各自 80 Gbps（合计 320 Gbps）”的容量放大。
2. **容量感知 OD 矩阵（traffic.py）**
   - 新增 `capacity_aware: true` 选项：先按 gravity/hotspot 权重构造 OD 权重，再用迭代比例拟合（IPF）把每个 GS 的源/宿行和列缩放到 `load_fraction × GS 总容量`，避免流量生成器只保证总量、不保证单站输入 ≤ 接入容量。
   - 配置 `s1/s4/s5/s6/s4_failure` 已开启。
3. **LoadAware 阻尼（flow_engine.py）**
   - 路由配置新增 `damping_alpha`（默认 1.0 保持旧行为；beta 配置为 0.35）。拥塞惩罚使用上一周期和当前周期的指数滑动平均负载，而不是上一周期的瞬时负载，用于抑制 100k 下的逐周期绕路震荡。
4. **CGR-lite（routing.py + flow_engine.py）**
   - 新增协议名 `cgr_lite`（别名 `cgr`）：在 SP 的时延权重上叠加“下一路由周期将离开接触集合”的 ISL 边惩罚（`cgr_outage_penalty_ms`，默认 25 ms），即一周期接触前瞻。它是精简版 CGR：不等价于完整 contact-plan 时间扩展图，但在流级引擎中显式使用了接触计划信息。
5. **整星故障（flow_engine.py + graph.py）**
   - `failures` 支持 `sat_indices` 或 `n_random_sats`（+seed）：自动把故障星的所有 ISL 边加入失败集合，并在构建 EpochGraph 时排除故障星的 ISL 边与 GS 附着候选，避免经故障星的虚假路径；已用小场景验证（S1 故障 2 星 → 第 2 周期 8 条 ISL 失败）。
6. **配置**
   - 所有 P2 配置加入 `capacity_aware: true`、`damping_alpha: 0.35`、`cgr_outage_penalty_ms: 25.0` 和 `cgr_lite` 协议。

## 2. beta-1 结果（当前代码，2 核 / 3.8 GB）

### S1 1,584 星 / 1,000 流 / 0.5 负载 / 600 s（完整 6 协议）

| 协议 | 交付率 | 时延(ms) | 跳数 | 最大利用率 | 回退 | 计算(s) |
|---|---:|---:|---:|---:|---:|---:|
| sp | 1.000 | 38.3 | 12.2 | 0.44 | 0 | 0.7 |
| load_aware | 1.000 | 38.3 | 12.2 | 0.44 | 0 | 0.7 |
| cgr_lite | 1.000 | 38.3 | 12.2 | 0.44 | 0 | 0.8 |
| hierls | 1.000 | 74.5 | 22.5 | 0.77 | 0 | 0.6 |
| geogrid | 1.000 | 59.8 | 17.5 | 0.48 | 0 | 0.7 |
| srv6 | 1.000 | 38.3 | 12.2 | 0.44 | 0 | 0.8 |

S1 在共享容量 + IPF 流量下仍无拥塞（负载 0.5 且每 GS 输入受容量约束），各协议只体现路径长度/时延差异。

### S4 50k / 10,000 流 / 0.8 负载 / 600 s（完整 6 协议）

| 协议 | 交付率 | 丢包率 | 时延(ms) | 跳数 | 最大利用率 | 回退 | 计算(s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| sp | 0.210 | 0.790 | 79.3 | 33.5 | 3.77 | 0 | 14.7 |
| load_aware | 0.218 | 0.782 | 79.4 | 33.8 | 3.89 | 0 | 14.6 |
| cgr_lite | 0.210 | 0.790 | 79.3 | 33.5 | 3.77 | 0 | 14.6 |
| hierls | 0.266 | 0.734 | 194.9 | 90.1 | 5.03 | 0 | 3.4 |
| geogrid | 0.210 | 0.790 | 85.5 | 35.7 | 3.77 | 0.841 | 18.5 |
| srv6 | 0.210 | 0.790 | 79.3 | 33.5 | 3.77 | 0 | 14.4 |

**关键解释**：alpha 中 S4 在 0.8 负载下交付率 ~82%，是因为每条逻辑馈电边都按 80 Gbps 计（一个 GS 实际获得最多 320 Gbps）。beta 把 GS 总容量共享为 80 Gbps 后，多壳层间流量必须经 GS 桥接，网关成为真正的瓶颈（瓶颈类型仍为 `gs`，平均负载约为容量的数倍），交付率降到 21–27%。这是容量口径修正后的结果，不是代码回归。HierLS 在该口径下交付率反而最高（0.266），代价是 90 跳/195 ms；LoadAware 小幅改善（0.210→0.218）但阻尼并未扭转网关容量瓶颈；CGR-lite 在 S4 上与 SP 路径几乎相同（S4 的接触集合在相邻周期较稳定，接触前瞻惩罚未改变路径）。

## 3. 与 alpha 的对比与待办

| 项目 | alpha | beta-1 |
|---|---|---|
| 逻辑馈电边容量 | 每边 80 Gbps（4 边合计 320 Gbps） | 每 GS 每方向共享 80 Gbps，按负载比例分配 |
| OD 矩阵 | 全局总量 = load×总容量，单 GS 可超接入容量 | IPF 使每 GS 源/宿行和列 = load×单站容量 |
| LoadAware | 上一周期瞬时负载² 惩罚 | 指数滑动平均阻尼（α=0.35） |
| CGR | 未实现 | CGR-lite 一周期接触前瞻 |
| 故障 | 随机/指定 ISL 边 | 增加整星故障（ISL + GS 附着排除） |
| 协议覆盖 | S5 仅 SP/LoadAware/HierLS；S4 五协议 | S1/S4/S5/S6 六协议均完成（最终代码；见 §4） |

**beta-1 未完成/后续（按优先级）**
1. ~~在最终 beta 代码上重跑 S5 100k 与 S6 完整六协议~~（已完成，见 §4；per-scenario 汇总见 `scripts/aggregate_p2_beta.py`）。 
2. S4 实测显示瓶颈仍是共享网关容量；需要 ECMP/多路径、跨壳层 ISL 或 GS 多归属策略来降低桥接负载，之后再比较 LoadAware 阻尼/增量分流。
3. CGR-lite 需要更频繁的接触变化（更长窗口、动态候选/重分配）和先建后断机制，才能与 SP 拉开差异。
4. 多种子扫描与置信区间（10k/50k/100k × 负载 0.2/0.5/0.8 × 3–5 seeds）。
5. 热点故障/整星故障在 S4/S5 上的统计实验；HierLS 枢纽选择/区划优化；GeoGrid 壳层感知降低 SP 回退；100k GeoGrid/SRv6 跑通并汇总。


---

## 4. 补充（2026-12-22 晚）：S5 100k 与 S6 TLE 六协议最终重跑

在最终 beta 代码上重跑（2 核 / 3.8 GB；`python3 -m leo_p2.cli run --config configs/s5_100k_flow.yaml --protocol <p> --outdir results_beta/s5_100k`，S5 每协议墙钟 9–33 s；S6 每协议 7–9 s）。汇总脚本 `scripts/aggregate_p2_beta.py` 从各 `<proto>_summary.json` 生成 `results_beta/<scenario>/comparison.csv/json`。

### S5 100k / 10,000 流 / 0.8 负载 / 600 s（5 个 routing epoch）

| 协议 | 交付率 | 丢包率 | 时延(ms) | 跳数 | 最大利用率 | 回退 | 计算(s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| sp | 0.1932 | 0.8068 | 97.4 | 47.6 | 3.09 | 0 | 25.7 |
| load_aware | 0.1927 | 0.8073 | 97.4 | 47.6 | 3.05 | 0 | 20.6 |
| srv6 | 0.1932 | 0.8068 | 97.4 | 47.6 | 3.09 | 0 | 22.3 |
| hierls | 0.2253 | 0.7747 | 215.6 | 107.4 | 4.39 | 0 | 8.0 |
| geogrid | 0.1956 | 0.8044 | 98.8 | 48.2 | 3.09 | 0.890 | 31.7 |
| cgr_lite | 0.1932 | 0.8068 | 97.4 | 47.6 | 3.09 | 0 | 23.8 |

### S6 TLE（前缀 5,952 星、20,550 条候选中 11,656 条边）/ 2,000 流 / 0.5 负载 / 600 s（10 个 60 s epoch）

| 协议 | 交付率 | 丢包率 | 时延(ms) | 跳数 | 最大利用率 | 回退 | 计算(s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| sp | 1.0000 | 0.0000 | 40.18 | 23.3 | 0.488 | 0 | 6.8 |
| load_aware | 1.0000 | 0.0000 | 40.35 | 23.1 | 0.500 | 0 | 6.9 |
| srv6 | 1.0000 | 0.0000 | 40.18 | 23.3 | 0.488 | 0 | 7.3 |
| hierls | 0.9870 | 0.0130 | 72.74 | 46.7 | 1.197 | 0.033 | 6.4 |
| geogrid | 1.0000 | 0.0000 | 56.25 | 30.5 | 0.482 | 0.323 | 8.1 |
| cgr_lite | 1.0000 | 0.0000 | 40.29 | 23.6 | 0.497 | 0 | 7.5 |

要点：

- **S5 100k**：交付率 0.193–0.225，与 S4（0.210–0.266）同量级且整体更低——更大星数带来更长路径（平均 47.6 跳，S4 33.5 跳），共享 GS 瓶颈下丢包仍由网关容量主导。HierLS 交付率最高（0.225）但 107 跳 / 215.6 ms；LoadAware 在此口径下与 SP 持平（0.1927 vs 0.1932）；GeoGrid 89% 的 OD 回退到 SP；CGR-lite 与 SP 相同。
- **S6 TLE**：除 HierLS（0.987，3.3% 回退）外全部 1.0 送达；SP 40.2 ms、LoadAware 40.4 ms、CGR-lite 40.3 ms 接近；GeoGrid 56.3 ms（32% 回退）；HierLS 72.7 ms / 46.7 跳。TLE 场景在 0.5 负载下仍未饱和（最大利用率 0.49）。
- 所有数值以 `results_beta/<scenario>/comparison.csv` 与各 `<proto>_summary.json` 为准；旧（重跑前）的 S5/S6 结果已被覆盖。

## 5. S1 需求扰动集成（95% CI，`scripts/ci_ensemble.py`）

`capacity_aware: true` 下 OD 矩阵由 IPF 唯一确定，**换 traffic seed 不改变结果**（实测 5 个 seed 下 6 个协议所有指标的 sd = 0）。因此改用**需求扰动集成**：对 380 个 OD 的需求向量乘以 lognormal(σ = 0.2) 噪声并归一化到总需求不变（保持容量感知矩阵的量级），5 次独立抽样 × 6 协议（S1：1,584 星 / 20 GS / 1,000 流 / 0.5 负载），报告均值 ± 95% CI 半宽（t 分布，n = 5）：

| 协议 | 送达率 | 时延 ms | 跳数 | 最大利用率 |
|---|---:|---:|---:|---:|
| sp | 1.0000 ± 0.0000 | 38.29 ± 0.31 | 12.19 ± 0.08 | 0.464 ± 0.029 |
| load_aware | 1.0000 ± 0.0000 | 38.29 ± 0.31 | 12.19 ± 0.08 | 0.464 ± 0.029 |
| srv6 | 1.0000 ± 0.0000 | 38.29 ± 0.31 | 12.19 ± 0.08 | 0.464 ± 0.029 |
| hierls | 1.0000 ± 0.0000 | 74.39 ± 0.39 | 22.47 ± 0.13 | 0.767 ± 0.022 |
| geogrid | 1.0000 ± 0.0000 | 59.87 ± 0.31 | 17.49 ± 0.09 | 0.485 ± 0.012 |
| cgr_lite | 1.0000 ± 0.0000 | 38.29 ± 0.31 | 12.19 ± 0.08 | 0.464 ± 0.029 |

要点：S1 在 0.5 负载下六协议全部 1.0 送达；时延/跳数/利用率的 CI 半宽约为均值的 0.5–6%（时延 ±0.3 ms、跳数 ±0.1、利用率 ±0.01–0.03），协议间差异（SP 38.3 vs GeoGrid 59.9 vs HierLS 74.4 ms）远大于 CI；CGR-lite 与 SP 在 S1 上不可区分。产物：`results_beta/s1_ci/{ci_rows.csv,ci_rows.json,ci_summary.csv}`。

## 6. 2026-12-23 补充：ECMP / 多路径（④）与 15 s 亚 epoch（①）

面向运营商（星网公司）的优先级补强，P2 侧做两项：

**ECMP（`leo_p2/routing.py` + `flow_engine.py` + `tests/test_graph_routing.py`）**

- `RoutingSolution` 新增 `splits: dict[(sk, dk), dict[eid, share]] | None`；`route_ecmp` 按每个目的反向 Dijkstra 得到距离，再从源按 `dist` 递减的拓扑序把概率 `1` 对半/等分给所有满足 `dist[v] + w[eid] = dist[u]` 的下一跳，`shares[eid]` 累积其后所有 OD 的分流比例。
- `compute_routes` 注册 `ecmp`（时延权 = SP 权重）与 `ecmp_hop`（跳数权 = 1/边）；`flow_engine` 的边负载累加按 `shares` 分边累加，`paths` 仍保留主路径。新增测试校验：主路径合法、share 只在活跃边、源点流出之和 = 1、`avg_hops > 0`。
- 结果（`results_beta/ecmp/s1/comparison.csv`）：`ecmp` 与 `sp` 完全相同（12.195 跳 / 38.278 ms / max_util 0.443），因为 380 个 OD 中 **时延并列 0 个**；`ecmp_hop` 有 **88 / 380（23%）** 个 OD 存在多条等跳下一跳 → 10.232 跳 / 43.422 ms / max_util 1.007。结论：LEO 几何时延连续，按最短路代价的 ECMP 几乎不分流；等跳 ECMP 能分流但时延更高。运营商若要真正的多路径负载均衡，需要“显式多路径 + 拥塞感知权重”。

**15 s 亚 epoch（`results_beta/subepoch/`）**

- CLI 已支持 `--routing-epoch`（float，秒），配置里 `routing.epoch_s` 亦可改；新增 `scripts/aggregate_subepoch.py` 把 `<proto>_summary.json` 汇总成 `comparison.csv`。
- S1（1,584 星 / 380 OD / 600 s）：60 s 周期（`results/s1_compare`）SP 12.01 跳 / 37.54 ms / 0.469 / 0.74 s；15 s 周期（`s1_epoch15`，6 协议，40 epochs）SP 12.24 跳 / 38.26 ms / 0.443 / 1.99 s；cgr_lite 12.24 / 38.26 / 0.443 / 2.00 s，load_aware 12.22 / 38.27 / 0.443 / 2.00 s，hierls 22.57 / 74.92 / 0.775 / 1.17 s，geogrid 17.54 / 59.95 / 0.521 / 1.60 s。
- S6 真实 TLE（10,532 星 / 120 s 窗 / 870 OD）：60 s 周期（2 epochs）SP 27.45 跳 / 40.58 ms / 0.393 / 11.25 s；15 s 周期（8 epochs）SP 27.63 跳 / 40.63 ms / 0.430 / 15.47 s；cgr_lite 27.68 / 40.67 / 0.430 / 18.94 s（60 s 下 27.50 / 40.60 / 0.393 / 11.38 s）。
- 结论：15 s 重路由对路径质量影响很小（S1 时延 +0.7 ms，S6 +0.05 ms），×4 的周期数只带来约 1.3–2.7× 的路由计算增长（S1 0.74→1.99 s，S6 11.25→15.47 s）；如果星上做 15 s 级重路由/切星，主要开销将在控制面泛洪/收敛而非路径质量，这仍是本平台的明确边界（无控制面逐消息模拟）。

## 7. 2026-12-23 补充：路由周期扫描（15/30/60/120 s）

在 §6 的 15 s 亚 epoch 结果上补了 30 s 与 120 s 两个周期点并合并成表/图：

- S1（1,584 星 / 380 OD / 600 s，6 协议）：SP 算路 15 s 1.987 s → 30 s 1.153 → 60 s 0.758 → 120 s 0.511 s（线性 ≈ 0.32 s 固定 + 0.042 s/epoch）；HierLS 1.170 → 0.778 → 0.542 → 0.424 s（0.021 s/epoch）；GeoGrid 1.596 → 0.889 → 0.630 → 0.485 s。SP 时延 38.263 / 38.253 / 37.539 / 38.196 ms（极差 1.9%）；HierLS 74.923 / 74.763 / 73.569 / 73.740 ms；GeoGrid 59.949 / 59.715 / 58.974 / 58.591 ms。`max_util` SP 0.443–0.469、HierLS 0.679（120 s）–0.775（15/30 s）。
- S6 完整 TLE（10,532 星 / 870 OD / 120 s，`sp`、`cgr_lite`）：SP 算路 15.470 / 13.428 / 11.252 / 12.601 s（1–8 个 epoch，固定开销约 11 s 主导，边际约 0.5 s/epoch）；cgr_lite 18.943 / 13.639 / 11.383 / 12.762 s；时延 40.545–40.625 ms（0.2%）。
- 产物：`results_beta/subepoch/{s1_epoch30,s1_epoch120,s6_120_epoch30,s6_120_epoch120}/`、`epoch_sweep.{csv,json,png}`、`scripts/epoch_sweep.py`。PC 图：`epoch_sweep.png`（左：算路时间 vs 周期，log-log；右：平均时延 vs 周期，近乎水平）。

## 8. 2026-12-23 晚：PC 投稿前补充实验 + 故障掩码 bug 修复

**故障掩码 bug（重要）**：`flow_engine._failed_at` 返回的是长度 E 的**布尔掩码**，而 `build_epoch_graph` 把它当“边下标数组”用（`failed[np.asarray(idx, dtype=int64)] = True`），于是掩码被转成 0/1，实际只焊掉了第 0、1 条边。之前“S4 随机 20 边无影响 / 整星故障”的结论都基于此 bug，不能引用。现在 `build_epoch_graph` 同时接受布尔掩码与下标列表（`test_build_epoch_graph_accepts_failure_mask_and_index_list`），并重跑了 S1 故障实验。

**与 PC 论文配套的新实验**（脚本在 `scripts/`，结果在 `results_beta/`）：

- **10k 场景 S3**（`P1/configs/s3_10k.yaml`：10 壳层 × 10 面 × 100 星 = 10,000；`P2/configs/s3_10k_flow.yaml`；`results_beta/s3_10k/load{0.2,0.5,0.8}/comparison.csv`）：SP 交付 1.000/0.978/0.677、时延 58.4/59.1/65.0 ms、max_util 0.23/1.16/1.86；HierLS 57.5 跳 / 125–131 ms、算路 0.9 s（SP 2.3 s）；GeoGrid 回退 66.6%。
- **S4/S5 需求扰动集成 CI**（`scripts/ci_ensemble_scale.py`，5 次 lognormal σ=0.2，SP）：S4 交付 0.2114 ± 0.0054、时延 79.24 ± 0.72 ms、max_util 3.830 ± 0.080；S5 交付 0.1914 ± 0.0047、时延 97.59 ± 0.28 ms、max_util 3.156 ± 0.036（`results_beta/{s4_ci,s5_ci}/`）。
- **活跃 GS 子集**（`results_beta/gs_subset/`）：S1 10/20/46 个活跃 GS：SP 时延 40.9/38.3/28.8 ms、跳数 12.3/12.2/9.1、max_util 0.44/0.44/0.25（交付 1.0）；S4 15/30/60 GS：交付 0.270/0.210/0.155、时延 113.4/79.3/91.3 ms、max_util 4.21/3.77/5.49。绝对数随配置变，网关瓶颈与排序不变。
- **故障实验**（`scripts/failure_experiments.py`，`results_beta/failures/`，故障窗 [240,360) s）：S1 0.5 负载下热点 top-5 ISL 边（21.8–23.0 Gbps，按窗口内平均负载选）→ 40/380 条路径改道，epoch 时延 38.368→38.400 ms（+0.03 ms），零丢包；整星 2 颗 +0.02 ms；随机 20 边 +0.01 ms。S1 0.8 负载：各变体交付 0.9970（随机 20 边 0.9968），热点 +0.03 ms（`results_beta/failures/s1_load0.8/`）。
- **拥塞感知多路径 `load_aware_ecmp`**（`routing.py`：LoadAware 权重 + 允许 `dist[v] < dist[u]` 且 `dist[v]+w ≤ dist[u]+slack_ms` 的下一跳等概率分流；`flow_engine` 为它计算拥塞惩罚；`scripts/run_mlp_experiment.py`）：S1 slack 2/5/10 ms → 13.0 跳 / 40.6–41.8 ms（SP 12.2/38.3），交付 1.0；S4 slack 5 → 交付 0.213（SP 0.210、LA 0.218）、时延 88.1 ms、max_util 3.98。多路径打不破网关瓶颈。
- **控制面代价模型（解析）**（`scripts/control_plane_cost.py`，`results_beta/control_plane/cost_model.csv`）：FIB/节点（SP）S1 2.93 / S4 0.58 / S5 0.18 / S6 3.40；HierLS 1.24–1.44。全球链路状态泛洪（每 epoch 每星一个 64 B LSA）占名义容量：S4 0.44%、S5 2.67%（默认 120 s 周期）——若 15 s 周期则 S4 3.56%、S5 21.3%；HierLS 区域泛洪 0.004%/0.013%（15 s 下 0.036%/0.107%）。收敛时间不建模（未给数字）。
- 测试：P2 从 10 项增到 **12 项**（+`test_load_aware_ecmp_slack_splits_and_conserves_demand`、+`test_build_epoch_graph_accepts_failure_mask_and_index_list`）；总 16 + 12 + 38 = 66。

**2026-12-23 深夜补全（投前低成本项）**：

- `ci_ensemble_scale.py` 增加 `--load-fraction`（按负载分目录、汇总含 `load` 列）；在 root 主机（Python 3.11 + numpy 2.3.5 / pandas 3.0.3，sgp4 用 cp311 wheel 解压到 `pydeps/`）批量跑完：**S4/S5 全部六协议 × 5 次**、**S3 三负载 × 六协议 × 5 次**。
  - S4：SP/SRv6/CGR-lite 0.2114±0.0054，LA 0.2181±0.0059，HierLS 0.2670±0.0057，GeoGrid 0.2113±0.0049；时延 79.2±0.7 / 79.2±0.7 / 194.8±1.4 / 85.5±0.7 ms；max_util 3.83–5.03（半宽 0.08–0.17）。
  - S5：SP/SRv6/CGR 0.1914±0.0047，LA 0.1914±0.0045，HierLS 0.2240±0.0051，GeoGrid 0.1940±0.0048；时延 97.6±0.3 / 97.6±0.3 / 216.8±1.3 / 99.0±0.4 ms。
  - S3 负载 0.8：SP 0.6698±0.0103、LA 0.6792±0.0090、HierLS 0.5542±0.0074、GeoGrid 0.6470±0.0074；负载 0.5：SP 0.9789±0.0100、HierLS 0.7655±0.0058；负载 0.2：全 1.000（HierLS 0.9996±0.0011）。
- S4 故障实验（`failure_experiments.py --scenario s4 --load-fraction 0.8 --protocols sp`，`results_beta/failures/s4_load0.8/`）：故障窗内最热 5 条 ISL 边负载 92–98 Gbps；焊掉后交付 0.21050→0.21049、时延 79.287→79.313 ms（+0.026 ms）、跳数 33.51→33.52；整星 2 颗与随机 20 边指标完全不变。S4 也不被热点 ISL 故障影响（瓶颈仍是网关）。
- P2 文档/测试计数不变（12 项）；推送后本地与远端一致。

## 9. 2026-12-24：PC 大修稿对应的引擎/模型补充（评审回应）

- **记账解耦消融**（`scripts/accounting_ablation.py` → `results_beta/accounting_ablation.json`）：S4 0.8 负载 DSP——旧记账（每条逻辑馈线 80 Gbps、无 IPF）0.823；共享 GS 容量（式 1）但不用 IPF 0.213；共享 + IPF 0.210。0.82→0.21 几乎全部来自共享容量记账。
- **控制面代价模型 v2**（`scripts/control_plane_cost.py` 重写；旧表保存为 `results_beta/control_plane/cost_model_v1_legacy.csv`）：状态按同一单位（每节点：K 个 FIB 条目×8 B + N 条 LSA×64 B；HierLS 1 父指针 + 区内 LSDB/摘要）：S1 102.8 vs 9.2 kB、S3 641 vs 33、S4 3202 vs 38、S5 6401 vs 45、S6 383 vs 13（HierLS 省 11–143×）。泛洪分母改为总活跃 ISL 容量（t=0 由引擎求和）：默认 epoch <0.0002%，15 s 周期 S5 342 Gbps 仍 <0.001%；旧 v1 的 “2.7% / 超 1% 预算” 是用了网关容量作分母，已撤回。ISL 总容量：S1 633,600、S3 3,385,400、S4 20,000,000、S5 40,000,000、S6 2,242,900 Gbps。
- **epoch 重复计时 + 过载场景扫描**（`scripts/epoch_sweep_runs.py` → `results_beta/epoch_runs/`，4-vCPU 主机、同进程 3 次重复）：S1 DSP 0.50+0.052·n_ep s（R²=0.9995；2.57/1.57/1.02/0.75，sd 0.06/0.11/0.02/0.01）；S6 全目录 DSP 0.14+0.60·n_ep（R²=0.999；4.95/2.44/1.33/0.78，sd 0.41/0.10/0.16/0.09）；旧单次非单调来自每个点都是新进程首次调用。S3 0.8 负载 × 6 协议 × 15–120 s：交付 SP 0.666/0.666/0.676/0.677、HierLS 0.561/0.560/0.558/0.561、GeoGrid 0.656/0.657/0.654/0.653、LA 0.688/0.688/0.692/0.686；时延变化 <0.4 ms。
- **ECMP 并列统计**（`scripts/ecmp_tie_stats.py` → `results_beta/ecmp_ties/`）：逐 epoch 在源点统计等代价下一跳（tol=1e-6 ms）：S1 10 epoch 全 0/380、S3 5 epoch 0/380、S6 TLE 10 epoch 0/870（25 epoch、12,290 OD-epoch）；最小正 gap 0.26 µs / 8.7 µs / 0.94 µs。S4/S5 未枚举。
- **LoadAware-ECMP 需求集成**（`s4_ci` 增第 7 个协议，5 次）：0.2142±0.0063、87.9±0.8 ms；配对差 vs LoadAware −0.0039±0.0005 delivery、+8.73±0.13 ms；vs DSP +0.0028±0.0011、+8.71±0.12 ms——相对单路径 LoadAware 更差（负结果）。
- 引擎未改；P2 测试仍 12 项。

## 10. 2026-12-24：大修第二轮（MCF 参照、匹配 Walker、S4/S5 并列、n=20、故障集成）

- **MCF 参照**（`scripts/mcf_reference.py` → `results_beta/mcf/`）：`s1` U*=0.500/max-thr 1.000（SP LP-util 0.662）；`s3`(0.8) 1.066/0.974；`s4` 1.617/0.809（SP LP-util 3.352）；`s5` 1.670/0.775（2.728）；`s6` 0.500/1.000；`s6m` 0.546/1.000。依赖 scipy（沙箱 pip 1.15.3，tuna 镜像）；脚本取候选路径见源码。
- **匹配 Walker**：`P1/configs/s6_matched_walker.yaml`、`P2/configs/s6_matched_walker_flow.yaml`（5,952 星，4 倾角组同数量、中位高度；50/30 站、2,000 流、0.5、60 s、600 s、2°/s）→ `results_beta/s6_matched_walker/comparison.csv`：SP 22.1 跳/41.4 ms/1.0/1.006；HierLS 44.8/93.4/0.767；GeoGrid 40.2/86.4/0.990/0.224；LA 41.6/1.0；SRv6/CGR 同 SP。
- **ECMP 并列**：`ecmp_ties/{s4,s5}_ties.csv`：S4 5 ep 0/870（min gap 19.9 µs）、S5 5 ep 0/380（40.4 µs）。
- **需求集成 n=20**：`ci_ensemble_scale.py` 增 `--rep-range`；s1_ci 六协议 n=20、s4_ci/s5_ci/s3_ci(0.8) 的 SP n=20（其余 n=5）。S4 SP 0.2105±0.0015/79.26±0.20；S5 0.1931±0.0018/97.24±0.27；S3(0.8) 0.6709±0.0038；S1 时延半宽 ±0.08–0.15 ms。
- **故障集成**：`failure_random_ensemble.py` → `failures/random_ensemble_s1*`（10 seeds，整星 2 颗 / 等边数 k=8 随机边 / 20 边 / hotspot5）：交付全 1.0；时延偏移 +0.004（CI<0.001）/+0.001/+0.013/+0.007 ms。
