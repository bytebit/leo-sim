# P3-epsilon 阶段报告——由 P1 TLE 接触区间驱动的真实接触中断

日期：2026-12-22　代码版本：`leo_p3 0.3.0-p3gamma` + `pto_max_interval_s`（新增选项）　状态：28 项测试通过

## 1. 目标

γ/δ 的中断窗口是人工设定的（固定起点、单链路、0.25–0.5 s）。本增量改用 **P1 的真实接触轨迹**驱动 `LinkSpec.outages`：在 S6 TLE 前缀世界（5,952 颗卫星、11,656 条 ISL 候选边、600 s、10 s 步长、5 s 捕获时延）的 P1 接触表里直接找“断开→重现”的接触间隙（gap），把间隙映射为切片上对应 ISL 边的 `outages`，再比较 TCP-SACK / QUIC / DTN / CBR。验证的是“接口与工作流能对接真实接触数据”，而不是统计意义上的分布结论（单一 OD、单一间隙）。

## 2. 数据与方法

### 2.1 接触间隙（P1 轨迹）

`P1/results/contacts/s6_10min.isl_contacts.csv`：12,187 条接触记录，覆盖全部 11,656 条候选 ISL 边；其中 531 条边有 ≥2 段接触，形成 531 个间隙，**时长 15–35 s、中位 25 s**（几何不可见 → 重新建链）。对比：S1 Walker 90 分钟接触表（`s1_90min.isl_contacts.csv`）3,168 条边全部只有 1 段接触（5–5400 s），**没有任何间隙**——因此 γ/δ 所用 S1 切片无法从接触表得到中断，必须换到 TLE 世界。

### 2.2 切片与 OD 选择（`scripts/run_p3_epsilon.py build`）

- P2 配置 `s6_tle_flow.yaml`（覆盖 `active_gs=20`、`n_flows=300`），SP + `collect_epoch_loads`，10 个 60 s epoch（约 10 s 墙钟）。
- 有向 ISL 边 id ↔ P1 边号：`P2 dir id = 2·e`（正向）/`2·e+1`（反向）→ `P1 edge_idx = eid // 2`。
- 候选：`paths_first` 中路径含有“间隙 ≥ 10 s 且 gap 结束 + 2.5 s 仍在 600 s 视界内”的 ISL 边的 OD。对每个 (OD, 间隙) 计算路径上各边在 **间隙所在 epoch** 的最小残差，取最大者。
- 选中：**OD 12→13**，36 跳，传播 63.45 ms；间隙 **[530.0, 555.0] s（25 s）**，位于 P1 边 4471（有向 id 8942，ISL，200 Gbps 标称、epoch 8 残差 197.16 Gbps）；该 epoch 路径最小残差 75.04 Gbps。`cap_scale = 0.05 / 75.04 = 6.66e-4` → 缩放后瓶颈 50 Mbps。
- 流活跃区间取 `[529.5, 531.5] s`（跨越间隙开始，间隙中段起无新数据），窗口到 557.5 s（间隙结束后留 2.5 s 恢复）；outage 只加在边 8942 上（间隙 [530, 555]）；其余链路/背景同切片。DTN 保管缓冲 3000 ms；QUIC 新增 `pto_max_interval_s = 1.0`（PTO 退避上限，见 §2.3）；TCP 沿用 RTO 上限 2 s。

### 2.3 引擎新增选项 `pto_max_interval_s`

QUIC 的 PTO 按 `srtt + max(4·rttvar, G) + max_ack_delay` 乘 `2^pto_count` 退避；在 25 s 的接触间隙里不加限制会退避到数十秒之后，链路恢复后要等很久才探测。新增 `TransportFlowSpec.pto_max_interval_s`（默认 `None` = 不限制，保持 β 行为）；本实验取 1.0 s。单元测试 `test_quic_pto_cap_shortens_recovery_after_long_outage`（0.6 s 中断、100 分组缓冲、0.15 s 活跃流）：capped 版 p95 686 ms vs uncapped 1919 ms，PTO 次数 13 vs 6，两者送达率 1.0。

## 3. 结果（8 次运行，`results_epsilon/epsilon_summary.csv`）

| 变体 | 协议 | 间隙 | goodput Gbps | 送达率 | 重传率 | p50 ms | p95 ms | max ms | 丢包 | 超时 | 唯一发送 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| tcp_nogap | tcp | 否 | 0.0141 | 1.0000 | 0.1265 | 67.2 | 216.6 | 439.3 | 419 | 0 | 2934 |
| tcp_contact | tcp | 是 | 0.0015 | 1.0000 | 0.3595 | 25001.4 | 25129.1 | 25382.7 | 40 | 15 | 310 |
| quic_nogap | quic | 否 | 0.0184 | 1.0000 | 0.0988 | 66.4 | 212.6 | 353.6 | 420 | 0 | 3832 |
| quic_contact | quic | 是 | 0.0015 | 1.0000 | 0.3217 | 25002.3 | 25257.9 | 25261.2 | 95 | 26 | 310 |
| dtn_nogap | dtn | 否 | 0.0500 | 1.0000 | 0 | 66.4 | 66.4 | 66.4 | 0 | 0 | 10417 |
| dtn_contact | dtn | 是 | 0.0500 | 1.0000 | 0 | 25214.7 | 25475.6 | 25504.6 | 0 | 0 | 10417 |
| cbr_nogap | cbr | 否 | 0.0500 | 1.0000 | 0 | 66.4 | 66.4 | 66.4 | 0 | 0 | 10417 |
| cbr_contact | cbr | 是 | 0.0129 | 0.2571 | 0 | 66.4 | 25066.4 | 25073.7 | 7739 | 0 | 10417 |

解读：

1. **无间隙对照**：DTN/CBR 稳定在 0.0500 Gbps（=缩放瓶颈 50 Mbps），时延 66.4 ms（传播 63.45 ms + 队列）。TCP 0.0141（28%）、QUIC 0.0184（37%）：36 跳路径 BDP ≈ 661 分组（50 Mbps × 127 ms / 9600 bit），2 s 传输（约 16 个 RTT）在慢启动超调丢包（419/420）后进入拥塞避免，尚未爬回 BDP——与 β 的“短流被 AIMD 恢复主导”一致。
2. **25 s 接触间隙**：间隙前只有 0.5 s，TCP/QUIC 各只发出 310 个唯一分组（慢启动 10→20→40→80→160）。间隙期间无 ACK：TCP 15 次 RTO（上限 2 s 退避）、QUIC 26 次 PTO（1 s 上限），重传率 36% / 32%；间隙结束后（555 s）全部 310 个分组最终送达（送达率 1.0），时延 p50 约为 25.0 s，goodput 0.0015 Gbps（仅间隙前发出的数据）。由于活跃区间在 531.5 s 已结束，间隙之后没有新数据可发——这里衡量的是“接触中断会吃掉多少本来要传的数据”，而不是恢复后的爬升（后者见 γ/δ）。
3. **DTN 存储-转发**：间隙期间 0.5 s 前已通过的 2,604 个 bundle 正常送达，其余 7,813 个（1.5 s × 50 Mbps = 9.38 MB）在边 8942 的保管缓冲（3000 ms × 133 Mbps 缩放容量 ≈ 50 MB）中等待，间隙结束后以残余速率排空（约 0.57 s）。结果：全部 10,417 个 bundle 送达、零丢包、零重传，goodput 0.0500 = 瓶颈全部；代价是时延 p50 25.21 s、p95 25.48 s、max 25.50 s（25 s 间隙 + 0.2–0.5 s 排空），即“把 25 s 的接触中断整体转化为时延”。
4. **CBR**：2 s 数据 10,417 包，只有间隙前通过的 2,604 包 + 缓冲里的少量（交付 2,678，送达率 0.257）成功；其余 7,739 包在 10 ms 缓冲中丢弃；goodput 0.0129 = 送达率 × 0.05。无重传机制，丢失即永久丢失。
5. **工程结论**：P1 接触表可以通过 `eid // 2` 直接映射到 P2/K3 的有向 ISL 边，`LinkSpec.outages` 接受任意时长、任意数量的接触间隙（本例 25 s、单条边），α/β/γ 的所有引擎与指标无需改动即可运行。真实 TLE 世界（5,952 颗前缀目录）的 SP 路径平均 20.3 跳、本例 36 跳，传播时延 63 ms 量级，属于 LEO 激光 ISL 的合理范围。

## 4. 验证

- `python3 -m pytest -q` → **28 passed**（新增 `test_quic_pto_cap_shortens_recovery_after_long_outage`）。
- 账目：`tcp_contact` 484 = 310 唯一 + 174 重传；`quic_contact` 457 = 310 + 147；`dtn_contact` 10,417 = 唯一 = 送达、无重传；`cbr_contact` 10,417 = 2,678 交付 + 7,739 丢弃；无间隙行唯一 = 送达。
- 接触映射核对：P1 边 4471 在 `s6_10min.isl_contacts.csv` 中有两段接触，间隙 [530, 555] 与运行中的 outage 窗口一致；P2 世界 `n_edges = 11,656` 与接触表边数一致、`n_dir = 23,472 = 2E + 2KA`。
- 墙钟：build 约 10 s；8 次运行累计约 10 s（最长 tcp_nogap 3.2 s）。

## 5. 限制

1. 单一 OD（12→13）、单一间隙（25 s，位于一条 ISL 边）、单次确定性运行；不同路径/间隙位置/时长（15–35 s）的分布尚未做集成。
2. 只用了 S6 **前缀** TLE 世界（5,952 颗，`s6_tle_flow.yaml`）以匹配已有 `s6_10min` 接触表；完整 10,532 颗目录的 P1 接触表（`s6_full_10min`，1,403 条有间隙的边，间隙 15–35 s）需要对应 P2 配置才能对齐边号。
3. 活跃区间只覆盖间隙开始后的 1.5 s，间隙后没有继续供给数据；因此 CC 流在恢复后的行为（慢启动/拥塞避免、RTO 清空 scoreboard 后顺序重传）没有在本实验展开——那部分由 γ/δ 覆盖。
4. GS 馈电链路仍按理想（无接触中断）；接触中断只施加在 ISL 边。
5. QUIC 的 PTO 上限 1.0 s 是模拟选项（默认不设限）；真实协议栈的值随实现而异。

## 6. 下一步

1. **间隙集成**：对同一路径的所有间隙（15–35 s）重复，并对多个 OD/路径取分布；给出 TCP/QUIC 送达率与 DTN 时延的分位区间。
2. **完整 10,532 颗目录**：新增 P2 配置指向 `P1/configs/s6_tle_starlink_full.yaml`，重算流级轨迹后复用本驱动（边号映射相同）。
3. **L4 真实协议栈回放**：在目标机上用 `tc/netem` 回放本间隙序列给 Linux TCP/quiche（本沙箱无 root/netns），核对抽象排序。
4. **CUBIC/BBR 类替代拥塞控制**；P2-beta S5/S6 重跑仍待完成。

## 7. 复现

```bash
cd P3
python3 -m pytest -q
python3 scripts/run_p3_epsilon.py build    # S6 前缀 TLE 切片 + 从 P1 接触表选间隙（约 10 s）
python3 scripts/run_p3_epsilon.py all      # 8 次运行 + 聚合（约 10 s；可加 --budget-s）
python3 scripts/run_p3_epsilon.py aggregate
```

产物：`results_epsilon/s6_contact_slice.json`（切片规格）、`results_epsilon/s6_contact_meta.json`（OD、间隙、缩放、outage 列表）、`results_epsilon/runs/<variant>.{summary,row}.json`（8 个）、`results_epsilon/epsilon_summary.{csv,json}`。
