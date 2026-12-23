# P3-gamma 阶段报告——链路中断、DTN 存储转发补充模式与多流公平性

日期：2026-12-22　代码版本：`leo_p3 0.2.0-p3beta`（新增 outages / DTN / RTO 恢复重构）　状态：27 项测试通过

## 1. 目标与范围

P3-beta 完成了 TCP-SACK / QUIC / MPQUIC 传输抽象与容量缩放切片实验。本增量（gamma）补上两块此前列为“下一步”的内容：

1. **链路中断（outage）与 DTN 补充模式**：给链路增加“残差为 0 的时间窗”，在 S1 maxdemand 切片上对出口 GS 馈电边注入 0 / 0.25 / 0.5 s 的中断，比较 TCP、QUIC、DTN 存储-转发（`protocol="dtn"`）与 CBR 的应对方式。
2. **多流公平性**：同一瓶颈上 2×TCP、2×QUIC、TCP+QUIC、2×MPQUIC(round_robin) 的每流 goodput 与 Jain 指数。

## 2. 新增/修改的模型能力

### 2.1 链路中断 `LinkSpec.outages`

- `LinkSpec(..., outages=[(t0, t1), ...])`：在 `t0 ≤ t < t1` 内链路残差为 0（`residual_at(t) == 0`），其余时间与服务模型不变（alpha/beta 引擎共用）。
- `_next_bg_boundary` 现在同时考虑背景台阶边界与中断的开/止时刻：零残差时链路在**下一个残差变化时刻**重试（`RETRY`），中断结束立即恢复服务；中断开始时若有分组正在服务，不抢占（alpha 近似，见报告 §7）。
- 中断期间到达的分组照常进入该链路的 FIFO 缓冲，缓冲满则尾部丢弃（因此 CBR/CC 流在浅缓冲下的丢包由缓冲深度决定）。

### 2.2 DTN 存储-转发抽象（`protocol="dtn"`）

切片级抽象，不是 BPv7/LTP 编码实现：bundle 视为原子分组；**无 ACK、无拥塞窗口、无端到端重传**；每个链路队列就是该跳的“保管存储”（`buffer_bytes`，实验里放大为 `custody_buffer_ms = 1000 ms` 的链路容量）；源端按 `app_rate_gbps`（实验取 1.0× 缩放后的残差容量）供给 bundle，链路可用时转发、不可用时在队列中等待；buffer 溢出才丢包。指标与其他协议一致（送达率、goodput、端到端时延、队列丢包）。

### 2.3 TCP RTO 后的恢复重构（重要修正）

复现中断实验时发现原 TCP 实现对 RTO 的处理不完整：超时后只把 `cwnd` 置 1 MSS 并重传最旧序号，但 `in_flight` 仍保留全部未确认分组，`in_flight_bytes` 继续占满窗口，导致无法继续重传/发送（在 0.25 s 中断后 goodput 掉到 0.008 Gbps 且 2.5% 序号永不送达）。现按 RFC 6675 风格修正：

- RTO 时 `ssthresh = max(FlightSize/2, 2 MSS)`、`cwnd = 1 MSS`、**清空 scoreboard（in_flight）**，记录 `rto_recover_to = highest_sent`，从 `last_cum + 1` 起按序重传；
- 在慢启动窗口内顺序重传 `≤ rto_recover_to` 的旧数据（`try_send_all` 的 RTO 恢复分支，且在 `end_s` 之后仍允许运行，直到重传完成）；累计 ACK 越过 `rto_recover_to` 后恢复正常发送新数据；
- 丢包检测（3 个更大已确认序号的 SACK 空洞）、每序号每 RTT 至多一次重传、`rto` 指数退避保持原样。

修正后：`test_tcp_sack_recovers_after_bottleneck_losses` 重新通过（送达率 1.0），中断实验的 TCP 结果从“卡死”变为可解释的退避恢复（§4）。

### 2.4 驱动

`scripts/run_p3_gamma.py`：`run --experiment outage|fairness --variant ...`、`all [--budget-s]`、`aggregate`。共 12 个中断运行 + 4 个公平性运行（每个运行写 `results_gamma/{outage,fairness}/<variant>.{summary,row}.json`，可断点续跑；16 次运行累计约 15 s）。

## 3. 实验设置

- 切片：`s1_maxdemand`（同 beta，`cap_scale=1e-3`，path0 = 7 跳 / 18.10 ms / 残差 57.444 Mbps；path1 备用 17 跳）。`active_s = 2.0 s`，窗口 4.0 s。
- 中断：作用于 path0 最后一条链路（出口 GS 馈电边，标称 80 Mbps、残差 57.44 Mbps），区间 `[0.5, 0.5 + gap]`，gap ∈ {0（对照）, 0.25, 0.5} s。
- 变体：`tcp`（paced，10 ms 缓冲）、`quic`（paced，10 ms 缓冲）、`dtn`（保管缓冲 1000 ms，源速率 1.0×残差 = 57.44 Mbps）、`cbr`（1.0×残差，10 ms 缓冲）。
- 公平性（无中断）：`active_s = 1.5 s`、窗口 3.0 s，同一 maxdemand 切片；两条流同起同止、同路径（MPQUIC 用双路径 round_robin）；`2tcp`、`2quic`、`tcp_quic`、`2mpquic_rr`。

## 4. 结果

### 4.1 中断 / DTN（12 次运行，`results_gamma/gamma_outage.csv`）

| 变体 | 协议 | gap s | goodput Gbps | 送达率 | 重传率 | p50 ms | p95 ms | 队列丢包 | 超时 | 恢复事件 |
|---|---|---|---|---|---|---|---|---|---|---|
| tcp_nogap | tcp | 0 | 0.0369 | 1.0000 | 0.0327 | 18.9 | 32.9 | 191 | 0 | 2 |
| tcp_gap0.25 | tcp | 0.25 | 0.0122 | 1.0000 | 0.1328 | 18.9 | 259.7 | 239 | 2 | 2 |
| tcp_gap0.5 | tcp | 0.5 | 0.0109 | 1.0000 | 0.1460 | 18.9 | 511.7 | 240 | 3 | 2 |
| quic_nogap | quic | 0 | 0.0370 | 1.0000 | 0.0239 | 18.7 | 32.8 | 189 | 0 | 2 |
| quic_gap0.25 | quic | 0.25 | 0.0206 | 1.0000 | 0.0535 | 18.7 | 79.3 | 238 | 2 | 3 |
| quic_gap0.5 | quic | 0.5 | 0.0174 | 1.0000 | 0.0635 | 18.7 | 85.5 | 240 | 3 | 3 |
| dtn_nogap | dtn | 0 | 0.0574 | 1.0000 | 0.0000 | 18.7 | 18.7 | 0 | 0 | 0 |
| dtn_gap0.25 | dtn | 0.25 | 0.0574 | 1.0000 | 0.0000 | 268.7 | 268.7 | 0 | 0 | 0 |
| dtn_gap0.5 | dtn | 0.5 | 0.0574 | 1.0000 | 0.0000 | 518.7 | 518.7 | 0 | 0 | 0 |
| cbr_nogap | cbr | 0 | 0.0574 | 1.0000 | 0.0000 | 18.7 | 18.7 | 0 | 0 | 0 |
| cbr_gap0.25 | cbr | 0.25 | 0.0507 | 0.8819 | 0.0000 | 32.5 | 32.5 | 1413 | 0 | 0 |
| cbr_gap0.5 | cbr | 0.5 | 0.0435 | 0.7569 | 0.0000 | 32.5 | 32.5 | 2909 | 0 | 0 |

解读：

1. **DTN 存储-转发**：两种 gap 下 goodput 都等于供给速率 0.0574 Gbps（=1.0× 残差）、送达率 1.0、零丢包/重传/超时；全部代价体现为时延——p50 = p95 = p99 = 18.7 + gap ms（268.7 ms 与 518.7 ms）。这个整齐的“常数平移”来自供给速率恰好等于瓶颈残差（57.44 Mbps）：中断期间积压 `gap × 57.44 Mbps` 的 bundle 在链路恢复后以同样的速率被服务，积压永不排空（服务率 = 到达率），FIFO 队列长度恒定为 outage 期间的积压，故每个后续 bundle 都恰好额外等待一个 gap。若供给低于瓶颈（或保管存储有配额/丢弃策略），积压会在恢复后逐步排空，时延呈衰减尾巴。这是存储-转发的本质：以时延（与存储）换零丢包、零重传。
2. **CBR 固定速率**：没有重传，浅缓冲（10 ms）在中断期间被连续到达淹没 → 送达率 0.8819 / 0.7569、队列丢包 1413 / 2909，goodput 降到 0.0507 / 0.0435；时延只比无中断高约 14 ms（中断后队列排空），过载以丢包吸收。
3. **TCP（paced，10 ms 缓冲）**：中断期间无 ACK → RTO（超时 2 / 3 次），每次超时按 §2.3 清空 scoreboard、`cwnd = 1 MSS`、RTO 指数退避（上限 2 s），并从 `last_cum + 1` 起按慢启动窗口顺序重传旧数据（每次超时后 `rto_recover_to` 保持为中断前最高已发序号）。中断结束后首轮重传触发累计 ACK，此后 cwnd 从 1 MSS 每 RTT 翻倍（约 7–8 个 RTT 才回到 200 分组量级），而 2.0 s 的有效传输只剩约 1.0–1.25 s；到窗口结束时 cwnd 仅恢复到 44 / 38 分组（无中断对照 171），重传总数 389 / 390（= 无中断的 260 + 约 130 次由 RTO 恢复与重复丢包引起）。结果：唯一发送 2540 / 2281 包（无中断 7679），goodput 0.0122 / 0.0109（无中断的 33% / 30%），重传率 13.3% / 14.6%，p95 259.7 / 511.7 ms（≈ 传播与队列时延 + 一个退避后的 RTO 等待），p99 328.5 / 582.9 ms；送达率 1.0（超时重传最终补齐全部序号）。4. **QUIC**：PTO 探测（超时 2 / 3 次）按 RFC 9002 不重置拥塞窗口；链路恢复后，时间阈值丢包检测把中断期间未送达的 `wire` 当成批丢失并重传（loss 事件 = 重传数 238/240，与总丢包一致），窗口只按拥塞事件减半一次。goodput 0.0206 / 0.0174（无中断的 56% / 47%），重传率 5.4% / 6.4%，p95 79.3 / 85.5 ms。
5. **同一条中断、四种应对**：DTN（保管存储、无重传）保吞吐付时延；CBR 保简单付丢包；TCP/QUIC 二者都付（丢包重传 + 窗口恢复），本抽象下 TCP 的超时退避/Timestamps 缺失在中断场景中明显吃亏，QUIC 的 PTO + 时间阈值检测恢复更快。这一排序来自单次确定性运行，机制解释与数值同样重要。

### 4.2 多流公平性（4 次运行，`results_gamma/gamma_fairness.csv`）

| 变体 | 流 | 总 goodput Gbps | Jain | 每流 goodput Gbps | 最大 p95 ms | 超时 |
|---|---|---|---|---|---|---|
| 2tcp | tcp+tcp | 0.0328 | 0.963 | [0.0132, 0.0196] | 71.3 | 0 |
| 2quic | quic+quic | 0.0518 | 0.935 | [0.0328, 0.0191] | 33.7 | 0 |
| tcp_quic | tcp+quic | 0.0335 | 0.941 | [0.0125, 0.0209] | 76.0 | 0 |
| 2mpquic_rr | mpquic+mpquic | 0.0861 | 0.975 | [0.0500, 0.0362] | 43.1 | 0 |

- 四条流组合的 Jain 指数在 0.935–0.975，共享同一瓶颈队列时 AIMD 基本公平；每流的差异（如 2tcp 的 0.0132 vs 0.0196）来自两条流错开的慢启动超调/丢包时刻，而不是调度歧视（同一时刻二者的 cwnd/丢包历史不同）。
- 两条流的总 goodput 可以高于单流同变体（2quic 0.0518 vs 单流 quic 0.0353；2tcp 0.0328 ≈ 单流 0.0352）：两条流各自的慢启动与丢包恢复在时间上交错，瓶颈队列更连续地被占用；这不是“加流增容”，而是单流短传输受 AIMD 恢复拖累的镜像。
- `2mpquic_rr` 总 goodput 0.0861（单流 mpquic_rr 的 0.0676 的 1.27 倍），Jain 0.975——双路径 round_robin 下每条流各自填两条路径，聚合吞吐进一步提高但受双路径合计 133.6 Mbps 残差约束。
- `tcp_quic` 对中 QUIC 流（0.0209）高于 TCP 流（0.0125），与 4.1 中“同一中断/丢包下 QUIC 恢复更快”一致；但两条流共享队列时差异较单流小。

## 5. 验证

- `python3 -m pytest -q` → **27 passed**（新增 4 项）：
  - `test_outage_zeroes_residual_and_retries_when_link_resumes`：中断窗口内 `residual_at=0`、`_next_bg_boundary` 给出中断开始/结束时刻、CBR 流在中止后全部送达且 p95 时延包含等待；
  - `test_dtn_store_and_forward_rides_out_outage`：8 MB 保管缓冲下 DTN 全程送达、零重传/超时、无 cwnd（平均 cwnd 0.0）、p95 包含中断等待；
  - `test_dtn_shallow_buffer_drops_but_never_retransmits`：浅缓冲下 DTN 丢包但不重传；
  - `test_dtn_validation_requires_single_path`：DTN 仅接受单路径。
- 既有 23 项（alpha 10、builder 2、transport 12 含 TCP/QUIC 丢包恢复、MPQUIC 三调度器、pacing 微突发）全部继续通过；TCP RTO 重构由 `test_tcp_sack_recovers_after_bottleneck_losses` 覆盖。
- 账目核对：DTN 运行 `sent = unique = delivered`（无重传）；CBR 中断运行 `created = delivered + dropped`（无重传机制）；中断运行所有协议 `unique_sent = delivered`（除 CBR 外，CC/DTN 最终都送达）；γ 结果 16 行 CSV 与各 `*.summary.json` 一致。

## 6. 已知限制（gamma 边界）

1. 中断仅在单条链路、单次、固定起点 `[0.5, 0.5+gap]`；未覆盖多链路同时中断、周期性/随机接触中断（可用 P1 `contact_intervals` 驱动）与中断发生在慢启动早期/拥塞避免期等不同相位。
2. 中断期间“正在服务”的分组不被抢占（残差在服务开始时采样）；对 10 ms 缓冲的链路影响在 1–2 个分组以内。
3. DTN 抽象取 1000 ms 保管缓冲且源速率为 1.0× 残差（无拥塞控制），与 CC 协议的 10 ms 缓冲不同——这是“存储-转发 vs 丢包重传”的对比设计，不是等缓冲对比；DTN 的保管存储容量/溢出策略、接力（custody transfer）确认与多跳存储均未细化。
4. TCP 的 RTT 采样跳过重传分组（Karn），但未实现 Timestamps / min-RTT 过滤；QUIC 用单一 srtt 作为时间阈值基准（未用 min_rtt 过滤陈旧样本），也没有 QUIC 的 anti-amplification / 拥塞事件后的 pacing 暂停。中断后的恢复速度只反映本抽象的 AIMD + RTO/PTO 规则，不能直接等同于 Linux/QUIC 生产栈。
5. 容量缩放（`cap_scale=1e-3`）与单次确定性运行的限制与 beta 相同（§7 of beta 报告）。

## 7. 下一步

1. **参数集成与中断相位**：gap ∈ {0.1, 0.25, 0.5} × 起点 ∈ {慢启动期, 稳态期}，每个组合重复并给出区间；同时跑 CBR/DTN 等缓冲对照（DTN 保管缓冲 = 10 ms）以分离“协议”与“缓冲”因素；再加“DTN 源速率 < 瓶颈（如 0.8×）”以观察积压排空的时延尾巴。
2. **周期性接触中断**：把 P1 的 `contact_intervals` 映射为切片中断窗口，比较 TCP/QUIC 与 DTN 在整个接触周期上的完成时间分布。
3. **L4 真实协议栈回放**：`tc/netem` 回放同一中断序列给 Linux TCP（CUBIC/BBR）与 `quiche`/`msquic`，校验抽象模型的相对排序（尤其“PTO 不缩窗 vs RTO 缩到 1 MSS”）。
4. **事务型多流/多路径**：多流多路径 MPQUIC 的耦合调度与公平性；拥塞控制换成 CUBIC/BBR 类（有状态非线性）与 AIMD 的差异。
5. P2-beta 的 S5/S6 最终重跑仍待完成（环境/时间原因）。

## 8. 复现

```bash
cd P3
python3 -m pytest -q                     # 27 passed
python3 scripts/run_p3_beta.py build     # 若尚未生成 results_beta/slices/*.json
python3 scripts/run_p3_gamma.py all      # 16 次运行 + 聚合（约 15 s；可加 --budget-s 续跑）
python3 scripts/run_p3_gamma.py aggregate
# 单次：
python3 scripts/run_p3_gamma.py run --experiment outage --variant tcp_gap0.5
python3 scripts/run_p3_gamma.py run --experiment fairness --variant tcp_quic
```

产物：`results_gamma/outage/<variant>.{summary,row}.json`（12 个）、`results_gamma/fairness/<variant>.{summary,row}.json`（4 个）、`results_gamma/gamma_outage.{csv,json}`、`results_gamma/gamma_fairness.{csv,json}`。
