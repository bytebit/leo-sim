# P3-beta 阶段报告——K3 传输切片引擎（TCP-SACK / QUIC / MPQUIC）

日期：2026-12-22　代码版本：`leo_p3 0.2.0-p3beta`　状态：K3-beta 传输抽象引擎完成，23 项测试通过；DTN 补充模式与 L4 真实协议栈回放留待下一增量

## 1. 目标与范围

P3-alpha 给出了逐分组的切片引擎（CBR 探测流 + K2 流体背景 + FIFO/drop-tail 链路）。P3-beta 在同一套链路模型上加入**传输层抽象**：TCP-SACK、QUIC（RFC 9002 风格）与 MPQUIC（多路径调度），并在 S1 的容量缩放切片上与 CBR 对照。传输模型是**切片级抽象**（不是 wire-level 协议实现），目的是在可控瓶颈下比较拥塞控制/恢复/多路径调度在 LEO ISL 切片上的相对行为，而不是预测某个真实协议栈的绝对性能。

## 2. 传输引擎模型（`leo_p3/transport_engine.py`）

事件驱动、仅标准库；链路与 `packet_engine` 完全同构（FIFO 字节队列、尾部丢弃、逐 epoch 残差容量 `C_res = max(0, C_eff − λ_bg)`、逐跳传播时延含出口跳）。所有传输流共享同一组链路状态，因此多流竞争同一瓶颈时天然共享队列与残差容量。

共同假设：
- 数据分组为 MTU 大小（1200 B），每流一个数据序号 `seq`；发送受拥塞窗口 `cwnd`（字节）与拥塞状态约束，初始窗口 10 MSS，最小窗口 2 MSS；应用层默认无限供给（bulk），可用 `app_rate_gbps` 做速率受限流。
- ACK 是小的控制分组，沿该路径的**反向**仅以传播时延返回（不排队、不丢失），ACK 延迟 = 路径逐跳传播时延之和（对称假设）。
- ACK 帧携带累积确认 + SACK/ACK 区间；重传由发送端在检测到丢失后进行。
- 计时器事件带 token，过期的计时器被忽略。

协议差异（本 beta 的抽象定义）：

| 机制 | TCP-SACK（`tcp`） | QUIC（`quic`）/ MPQUIC（`mpquic`） |
|---|---|---|
| 序号空间 | 数据序号 `seq`（重传复用同一序号） | 包号 `wire` 与数据 `seq` 分离（每个路径独立 `wire` 计数，重传用新 `wire`） |
| 丢包检测 | SACK scoreboard：同一 `seq` 之上有 ≥3 个更大序号被 ACK/SACK → 丢失；同一 `seq` 至多每 RTT 重传一次 | RFC 9002 风格：包阈值 3（`wire ≤ largest_acked − 3`）或时间阈值 `9/8·max(srtt, latest_rtt)`；单遍前缀扫描 |
| 超时 | RFC 6298 RTO：`srtt + max(G, 4·rttvar)`，范围 50 ms–2 s，指数退避；超时重传最旧未确认序号，`cwnd = 1 MSS` | PTO：`srtt + max(4·rttvar, G) + max_ack_delay`，指数退避；发送 1–2 个 probe；清零于新 ACK |
| 拥塞控制 | 慢启动（每 ACK 字节 +1）、拥塞避免（每 RTT +1 MSS）、新丢包事件时 `ssthresh = cwnd/2`、`cwnd = ssthresh`（时间标记恢复） | 同左（NewReno 类 AIMD，恢复期 `recovery_start` 之后发送的分组才计入增长；2 MSS 下限） |
| ACK 策略 | 延迟 ACK：每 2 个顺序包立即 ACK，单包等待 40 ms；乱序立即 ACK；重复段立即 ACK | 每 2 个顺序包立即 ACK，`ack_delay = 0`（等价于逐包 ACK）；乱序/重复 wire 立即 ACK |
| Pacing | 可选令牌桶（`pacing=True`）：`rate = gain·cwnd/srtt`，慢启动 gain 2.0、拥塞避免 gain 1.25，突发 10 MSS；只对新数据生效 | 同一实现 |
| 多路径 | — | 每路径独立 `cwnd`/`wire`/丢包检测/恢复；流级 `seq` 共享；调度器：`round_robin`（按路径轮询，cwnd 与令牌都可用才发）、`min_rtt`（选 `srtt` 最小的 cwnd 未满路径，令牌不足时**等待**首选路径，仅在首选 cwnd 满时溢出到备用路径）、`redundant`（每个 `seq` 在所有路径各发一份，接收端按 `seq` 去重，首个到达副本计入时延） |

未建模（beta 边界）：握手/0-RTT、流控与多流 HOL、ACK 丢失或逆向排队、ECN/AQM、应用层流调度、路由重收敛/接触中断（切片固定 epoch 0 路径）、pacing 对重传的作用。

## 3. 切片与容量缩放

`build_multipath_spec` 在同一切片上为同一 OD 生成 1 条边不相交备用路径（对主路径边施加 1e6 ms 惩罚后 Dijkstra，共享边即拒绝）。两条 S1 切片（SP 背景，buffer 10 ms）：

| 切片 | `cap_scale` | path0：跳/传播/`r_epoch` | path1（备用）：跳/传播/`r_epoch` | 缩放后 BDP（path0，RTT=2×传播，1200 B） | 瓶颈缓冲（GS 边） |
|---|---|---|---|---|---|
| `s1_maxdemand`（OD 0→1） | 1e-3 | 7 / 18.10 ms / 57.444 Gbps | 17 / 31.67 ms / 76.178 Gbps | 216.6 分组（RTT 36.2 ms，57.44 Mbps） | 100 kB = 83 分组（0.38 BDP） |
| `s1_headroom`（OD 4→13） | 5e-4 | 22 / 59.60 ms / 65.171 Gbps | 20 / 64.73 ms / 67.903 Gbps | 404.6 分组（RTT 119.2 ms，32.59 Mbps） | 50 kB = 42 分组（0.10 BDP） |

容量缩放规则：`cap_nominal`、`cap_eff(epoch)`、`bg(epoch)` 同乘 `s`，因此每条链路的残差/容量比例与 buffer 时间（`buffer_ms`）不变，传播时延不变；`r_epoch` 与各协议的有效瓶颈变成 30–60 Mbps 量级。原因：未缩放时 BDP 为 `650k–1.6M` 分组（path0 57 Gbps×36 ms/9600 bit、65 Gbps×119 ms），在 2 核 VM 的 Python 事件引擎上不可能完成慢启动；缩放后一次运行 0.2–6 s。**缩放只用于可比性**：同一切片内所有协议使用同一缩放，结论是相对比较，不是绝对容量预测（§7）。

运行参数：`s1_maxdemand` 流活跃 1.5 s、窗口 3 s；`s1_headroom` 流活跃 3 s、窗口 5 s；1200 B 分组；IW 10；RTO 50 ms–2 s；所有 CC 变体默认 `pacing=True`，另有 `quic_nopacing` 对照；TCP 另有无延迟 ACK 对照 `tcp_nodelack`。

## 4. 结果

18 次运行（2 切片 × 9 变体）汇总（`results_beta/beta_summary.csv`；`util = goodput / r_epoch(scaled) × 100%`；`t/o` 为 RTO+PTO 次数，`rec` 为丢包恢复事件次数，`cwnd` 为各路径平均 cwnd 之和（分组））：

| 切片 | 变体 | goodput Gbps | util | 送达率 | 重传率 | p50 ms | p95 ms | p99 ms | 发送分组 | 路径发送 | rec | t/o |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| maxdemand | cbr_1.00 | 0.0575 | 100.0% | 1.0000 | 0 | 18.69 | 18.69 | 18.69 | 8976 | 8976 | 0 | 0 |
| maxdemand | cbr_1.25 | 0.0585 | 101.8% | 0.8145 | 0 | 45.90 | 46.03 | 46.07 | 11220 | 11220 | 0 | 0 |
| maxdemand | tcp | 0.0352 | 61.2% | 1.0000 | 0.0452 | 18.86 | 33.71 | 85.75 | 5752 | 5492 | 2 | 0 |
| maxdemand | tcp_nodelack | 0.0353 | 61.5% | 1.0000 | 0.0448 | 18.69 | 33.88 | 85.71 | 5778 | 5519 | 2 | 0 |
| maxdemand | quic | 0.0353 | 61.4% | 1.0000 | 0.0332 | 18.69 | 33.88 | 85.54 | 5698 | 5509 | 2 | 0 |
| maxdemand | quic_nopacing | 0.0525 | 91.3% | 1.0000 | 0.0214 | 25.52 | 31.73 | 80.53 | 8378 | 8199 | 1 | 0 |
| maxdemand | mpquic_rr | 0.0676 | 117.6% | 1.0000 | 0.0506 | 32.66 | 70.83 | 117.68 | 11118 | 5509/5046 | 4 | 0 |
| maxdemand | mpquic_minrtt | 0.0681 | 118.6% | 1.0000 | 0.0549 | 32.66 | 71.00 | 117.93 | 11260 | 5509/5133 | 4 | 0 |
| maxdemand | mpquic_red | 0.0309 | 53.8% | 1.0000 | 0.0649 | 18.69 | 43.06 | 85.15 | 10333 | 4831/4831 | 4 | 0 |
| headroom | cbr_1.00 | 0.0326 | 100.0% | 1.0000 | 0 | 62.12 | 62.12 | 62.12 | 10183 | 10183 | 0 | 0 |
| headroom | cbr_1.25 | 0.0328 | 100.8% | 0.8061 | 0 | 84.98 | 85.16 | 85.22 | 12729 | 12729 | 0 | 0 |
| headroom | tcp | 0.0100 | 30.8% | 1.0000 | 0.0966 | 62.42 | 210.66 | 212.42 | 3467 | 3132 | 3 | 0 |
| headroom | tcp_nodelack | 0.0101 | 31.0% | 1.0000 | 0.0945 | 62.12 | 210.71 | 212.37 | 3481 | 3152 | 3 | 0 |
| headroom | quic | 0.0153 | 47.0% | 1.0000 | 0.0608 | 62.12 | 209.18 | 211.83 | 5095 | 4785 | 2 | 0 |
| headroom | quic_nopacing | 0.0096 | 29.6% | 1.0000 | 0.0243 | 62.42 | 75.38 | 211.54 | 3089 | 3014 | 1 | 0 |
| headroom | mpquic_rr | 0.0290 | 89.1% | 1.0000 | 0.0666 | 67.38 | 210.85 | 222.50 | 9724 | 4785/4291 | 4 | 0 |
| headroom | mpquic_minrtt | 0.0365 | 112.1% | 1.0000 | 0.0488 | 62.42 | 81.57 | 214.20 | 11998 | 7673/3740 | 3 | 0 |
| headroom | mpquic_red | 0.0140 | 43.0% | 1.0000 | 0.0650 | 62.12 | 80.40 | 212.64 | 9371 | 4381/4381 | 3 | 0 |

说明：`util` 以 path0 的 `r_epoch` 为分母；多路径变体的总可用能力为 path0+path1（maxdemand 133.6 Mbps、headroom 66.5 Mbps），因此 `mpquic_*` 的 util 可超过 100%。单次运行 0.2–6.3 s（最长为 headroom 的 mpquic_minrtt）；18 次累计约 42 s。

## 5. 观察与解读

1. **CBR 对照给出容量/时延基线**：1.0× 时 100% 送达且时延等于传播时延（p50 = 18.69 / 62.12 ms，含首跳序列化）；1.25× 时送达率 0.81，p95 时延高出传播时延 27.9 ms（maxdemand）/ 25.6 ms（headroom），与“入口 + 出口两条 GS 边队列各自在残差速率下排空（13.9+13.6 ms / 12.3+11.2 ms）”一致。CBR 不降速，过载只能靠丢包吸收。
2. **AIMD 传输在短传输内受“慢启动超调—减半—拥塞避免爬升”主导**：所有 CC 变体送达率都是 1.0（有限数据在窗口内经重传全部送达），重传率 2–10%，但单路径 goodput 只有瓶颈残差的 30–61%（未 pacer 的 quic 例外，91%）。原因是首次慢启动倍增越过 `BDP + buffer` 后丢包，窗口减半进入拥塞避免；从半窗口每 RTT +1 MSS 爬回 BDP 需要约 `BDP/2` 个 RTT——maxdemand 约 108 RTT ≈ 3.9 s，headroom 约 200 RTT ≈ 24 s，均远大于 1.5 s / 3 s 的有效传输时间。因此表中 goodput 低不是守恒或实现错误，而是“Reno 类 AIMD + 短流”的预期特征；cwnd 平均值（如 maxdemand tcp 162 vs BDP 216）与这一图像一致。
3. **pacing 与缓冲深度的交互会翻转结论**：maxdemand（缓冲 0.38 BDP）上 paced quic 0.035 < unpaced 0.052，因为慢启动 gain 2.0 的令牌速率让 83 分组缓冲更早溢出、后续恢复事件更多；headroom（缓冲仅 0.10 BDP）上 paced quic 0.015 > unpaced 0.010：未 pacing 的 ACK 时钟微突发让 42 分组缓冲在 cwnd≈250（约 0.6 BDP）时就溢出，首次恢复后 cwnd 减半到 126、3 s 内只爬回 145；paced 版本首次恢复发生在 cwnd≈744，减半后仍有 372，第二次恢复后才降到约 190（§5.1）。两条切片都是**单次确定性运行**，差异主要来自首次/第二次丢包的时刻与次数（`rec` 2–3 次），不应解读为“QUIC 优于 TCP”或“pacing 优于不 pacing”：在同为 paced 的 maxdemand 上 tcp、tcp_nodelack、quic 三者 goodput 0.0352–0.0353、p95 33.7–33.9 ms 几乎相同，正说明在相同 AIMD/恢复抽象下协议标签本身不产生系统性差异。
4. **TCP 与 QUIC 的差异被抽象抹平**：延迟 ACK（40 ms）与逐包 ACK 在 p50 上几乎无差别（18.86 vs 18.69 ms），RTO 与 PTO 均未触发（`t/o = 0`）——所有丢包都被 dup-ACK/SACK 区间或 3 包/时间阈值判出并在 1–2 个 RTT 内重传，p95/p99 的高时延（33.9/85.8 ms；209/212 ms）正是重传等待的尾部。本 beta 的抽象没有刻意建模 QUIC 的握手/流多路复用/连接迁移，比较的是“序号语义 + 丢包检测 + 拥塞控制”这一共同内核。
5. **MPQUIC 多路径聚合有效**：`mpquic_rr` / `mpquic_minrtt` 在两条切片上均高于单路径（maxdemand 0.068 vs 0.052–0.035，headroom 0.029–0.037 vs 0.010–0.015），相当于利用了备用路径的 0.076 / 0.034 Gbps 残差。`min_rtt` 在 headroom 上明显偏向主路径（7673/3740 分组，67%/33%），goodput 0.0365 最高且 p95 81.6 ms 最低；`round_robin` 均分（4785/4291）但两路径 RTT 接近（121.7 vs 132.1 ms）时恢复事件落在两条路径，p95 升到 210.9 ms。maxdemand 上两调度器路径用量接近（5509/5046 vs 5509/5133），因为 `min_rtt` 只在主路径 cwnd 满时溢出，而主路径在 1.5 s 内大部分时间处于 cwnd 受限。`redundant` 每条路径各发 4831/4381 份、送达率 1.0，但 goodput 只有 0.031/0.014（约单路径的一半）——在“最终都能送达”的指标下它没有可观测收益，其代价是每条路径承受全部载荷；只有在丢包不可恢复或时延敏感的尾部分位场景才有价值，本实验未构造这类场景。
6. **无超时**：18 次运行 `t/o = 0`。这说明本 beta 的丢包都是“内嵌在 ACK 区间间的空洞”（可被 dup-ACK/SACK/阈值判出），没有出现整窗口尾丢失；RTO/PTO 的正确性由单元测试覆盖（`test_tcp_sack_recovers_after_bottleneck_losses`、`test_quic_recovers_after_bottleneck_losses` 和 4 包缓冲场景）。

### 5.1 未 pacing 的微突发（机制验证）

逐包事件引擎可以复现慢启动的 ACK 时钟微突发。机制上：慢启动中每个 ACK 确认约 2 个包却触发约 4 个新包（腾出的 in-flight + cwnd 增长），这些新包只在 ACK 返回的时段内放出，短窗口（如 cwnd=128）下 ACK 在不到 0.2 个 RTT 内成串返回，发送端瞬时速率可达瓶颈的 3–4 倍；headroom 切片的瓶颈缓冲只有 42 分组（0.10 BDP），一轮突发即溢出。pacing 把同一窗口摊到 `gain·cwnd/srtt` 的速率上（慢启动 gain 2.0，突发上限 10 包），单轮到达被限制在缓冲可吸收的范围内，因而 headroom 上 paced 的 goodput 明显高于未 pacing。单元测试 `test_pacing_avoids_initial_window_micro_burst`（12 分组缓冲 + IW 32）固定了这一行为：未 pacing 必丢包、pacing 不丢包。

## 6. 验证

- `python3 -m pytest -q` → **23 passed**：`test_packet_engine.py` 9 项（alpha 引擎：时延/队列/背景/位守恒等）；`test_slice_builder.py` 2 项；`test_transport_engine.py` 12 项：TCP/QUIC 无丢包批量传输（时延=传播、零重传、cwnd 增长）、TCP-SACK 瓶颈丢包恢复（送达率 1.0、有恢复/超时事件）、QUIC 瓶颈丢包恢复（丢包检测/恢复事件、送达率 1.0）、MPQUIC round_robin / min_rtt / redundant 调度语义、应用限速数据预算（521 包）、确定性重放、参数校验、容量缩放比例不变性、pacing 微突发抑制。
- 守恒/账目：所有运行 `unique_sent = delivered`（送达率 1.0）；`sent_total = unique_sent + 冗余副本 + 重传`；链路 `tx_bytes = tx_packets × 1200`；背景—残差容量沿用 alpha 的逐 epoch 记账（`cap_series` 与 `bg` 同乘 scale）。
- 性能：单次仿真 0.2–6.3 s（2 核 VM）；事件吞吐与 `分组数 × 跳数` 成正比；QUIC/MPQUIC 的 `wire` 模式经“累积 wire 前缀 + 仅存乱序 wire 的 ACK 区间 + 前缀扫描丢包检测”优化后，比逐 ACK 全表扫描快约 4 倍（同一场景 10.4 s → 2.9 s）。

## 7. 已知限制（beta 边界）

1. **容量缩放**：为可计算性把容量与背景同乘 1e-3 / 5e-4，BDP 从真实的 650k / 1.6M 分组降到 217 / 405 分组；传播时延与 RTT 保持真实。绝对 goodput 不可外推到真实切片；相对排序（多路径聚合、pacing×缓冲、AIMD 短流效应）在同缩放下有意义。
2. **单次确定性运行**：无随机种子集成；goodput 对丢包时刻敏感（§5 第 2–3 条），报告只陈述机制与本次数值，不做统计显著性声明。
3. **抽象传输**：无握手、流控、队头阻塞、ACK 丢失/逆向排队、ECN/AQM；TCP 使用“SACK 空洞 3 阈值 + 时间标记恢复 + RFC 6298 RTO”，不是某个具体内核实现；QUIC 的 PTO 仅按最旧未确认项探测；重传不经过 pacing。
4. **短流/无背景变化**：切片窗口取 epoch 0（60 s）且流活跃 ≤3 s，背景在该窗口内恒定，未覆盖跨 epoch 容量变化与路由重收敛。
5. **多流公平性、DTN、L4 真实协议栈回放**未包含在本增量。

## 8. 下一步

1. **公平性实验**：同一瓶颈上 2×TCP、TCP+QUIC、2×MPQUIC 的 Jain 公平指数与收敛时间；配额/调度对多路径的影响。
2. **参数集成**：多组 IW（10/32）、pacing gain、缓冲深度与活跃时长，给出 goodput/时延的分位区间而非单点。
3. **DTN 补充模式**（BPv7/LTP 抽象）：在切片上注入“残差为 0 的接触间隙”（按 P1 `contact_intervals` 或人工 outage），比较 TCP/QUIC（RTO 退避、重传）与存储-转发（bundle 在节点等待接触）的完成时间与开销。
4. **L4 真实协议栈回放**：把选定切片的逐跳速率/时延序列用 `tc`/`netem` 回放到真实 Linux TCP（CUBIC/BBR）与 `quiche`/`msquic`，校验抽象模型的量级与相对排序。
5. **性能/规模**：事件内核批量化（或迁移到 C++/Rust）、更长活跃时间（≥10 s）与“未缩放”切片的抽样校验。

## 9. 复现

```bash
cd P3
python3 -m pytest -q                       # 23 passed
python3 scripts/run_p3_beta.py build       # 生成 results_beta/slices/*.json（2 条多路径切片）
python3 scripts/run_p3_beta.py all         # 18 次运行（约 45 s）+ 聚合（可加 --budget-s 26 分段续跑）
python3 scripts/run_p3_beta.py aggregate   # 仅重算 results_beta/beta_summary.csv
# 单次运行：
python3 scripts/run_p3_beta.py run --slice s1_maxdemand --variant quic
```

产物：`results_beta/slices/{s1_headroom,s1_maxdemand}.json`（多路径切片规格）；`results_beta/runs/<slice>__<variant>/{summary,row,meta}.json`（每次运行的完整流/路径/链路明细）；`results_beta/beta_summary.{csv,json}`。
