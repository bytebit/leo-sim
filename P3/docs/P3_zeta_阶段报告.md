# P3-zeta 阶段报告——完整 TLE 目录上的接触中断，以及间隙后“resume”恢复

日期：2026-12-22　代码版本：`leo_p3 0.3.1-p3epsilon`（驱动扩展：`--dataset full`、resume 变体）　状态：28 项测试通过

## 1. 目标

ε 只在 S6 **前缀** TLE 世界（5,952 颗）的单一间隙上验证了“P1 接触表 → K3 outages”的工作流。本增量做两件事：

1. **完整目录**：新增 P2 配置 `P2/configs/s6_full_tle_flow.yaml`（`base_scenario: ../P1/configs/s6_tle_starlink_full.yaml`，完整 10,532 颗活跃目录）与 P1 接触表 `s6_full_10min.isl_contacts.csv`（20,550 条候选边、21,953 条接触、1,403 条边有间隙、间隙 15–35 s、中位 25 s），让 ε 驱动支持 `--dataset {prefix,full}`，在完整目录上重跑同一流程。
2. **resume 变体**：把流的活跃区间延长到“间隙结束后 1.0 s”（`active = [gap_start − 0.5, gap_end + 1.0]`，窗口不变），观察 TCP/QUIC 在 25–35 s 的接触中断之后如何恢复（ε 的 `contact` 变体在间隙中结束，只度量了“损失了多少”）。

## 2. 变更

- `P2/configs/s6_full_tle_flow.yaml`：与 `s6_tle_flow.yaml` 相同的流量/路由/失败参数，仅换成完整 TLE 基础场景（`s6_tle_starlink_full.yaml`，`max_sats 20000` → 10,532 条 TLE）。
- `scripts/run_p3_epsilon.py`：`build/all/aggregate` 增加 `--dataset prefix|full`（full 的产物写入 `results_epsilon/full/`，与 prefix 的 `results_epsilon/` 并存）；新增 `{tcp,quic}_resume` 变体（`RESUME_TAIL_S = 1.0`；CBR/DTN 不设 resume——CBR 在 35 s 间隙中会生成 22 万包、DTN 无窗口限速，计算上不可行，且它们的行为已由 contact 变体度量）。
- 引擎与测试无改动（28 passed）。

## 3. 完整目录切片（`build --dataset full`）

- P2 轨迹：`s6_full_tle_flow.yaml` + 覆盖 `active_gs=20`、`n_flows=300`；10,532 颗卫星、20,550 条 ISL 候选边（前缀为 5,952 / 11,656）、SP 平均 25.36 跳、10 个 epoch；build 约 23 s（world 约 9 s + 流级轨迹约 13 s）。
- 选中 **OD 13→17**：12 跳（10 条 ISL + 2 条 GS 馈电），传播 19.18 ms；间隙 **[370, 405] s（35 s）** 位于 P1 边 17579（有向 ISL id 35159，200 Gbps 标称、背景 0、残差 200 Gbps → 缩放后 125 Mbps）；间隙所在 epoch 6 的路径最小残差 80.0 Gbps（GS 馈电 80 Gbps 是瓶颈）→ `cap_scale = 0.05 / 80 = 6.25e-4`，缩放后瓶颈 50 Mbps。
- 流活跃 `[369.5, 371.5] s`（resume：`[369.5, 406.0] s`），窗口 407.5 s；outage 只加在边 35159 上；DTN 保管缓冲 3000 ms；QUIC `pto_max_interval_s = 1.0`，TCP RTO 上限 2 s。

## 4. 结果（完整目录，10 次运行，`results_epsilon/full/epsilon_summary.csv`）

| 变体 | 协议 | 间隙 | goodput Gbps | 送达率 | 重传率 | p50 ms | p95 ms | max ms | 丢包 | 超时 | 唯一发送 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| tcp_nogap | tcp | 否 | 0.0190 | 1.0000 | 0.0671 | 20.5 | 30.3 | 128.0 | 176 | 0 | 3948 |
| tcp_contact | tcp | 35 s | 0.0057 | 1.0000 | 0.2338 | 24.2 | 127.7 | 35009.0 | 176 | 21 | 1180 |
| tcp_resume | tcp | 35 s | 0.0004 | 1.0000 | 0.1758 | 20.9 | 80.2 | 35009.0 | 176 | 21 | 1688 |
| quic_nogap | quic | 否 | 0.0301 | 1.0000 | 0.0269 | 20.3 | 30.2 | 128.6 | 173 | 0 | 6270 |
| quic_contact | quic | 35 s | 0.0069 | 1.0000 | 0.1870 | 22.9 | 35009.3 | 35045.5 | 256 | 38 | 1443 |
| quic_resume | quic | 35 s | 0.0004 | 1.0000 | 0.1856 | 22.7 | 35009.2 | 35045.5 | 256 | 38 | 1457 |
| dtn_nogap | dtn | 否 | 0.0500 | 1.0000 | 0 | 20.3 | 20.3 | 20.3 | 0 | 0 | 10417 |
| dtn_contact | dtn | 35 s | 0.0500 | 1.0000 | 0 | 35020.3 | 35020.3 | 35020.3 | 0 | 0 | 10417 |
| cbr_nogap | cbr | 否 | 0.0500 | 1.0000 | 0 | 20.3 | 20.3 | 20.3 | 0 | 0 | 10417 |
| cbr_contact | cbr | 35 s | 0.0127 | 0.2541 | 0 | 20.3 | 20.3 | 35020.3 | 7770 | 0 | 10417 |

（resume 的 goodput 以 26.5 s 活跃区间为分母，故 0.0004 不可与其余行直比；resume 的读数看“唯一发送”与末行细节。）

解读：

1. **无间隙对照**：DTN/CBR 0.0500 Gbps、p50 20.3 ms。TCP 0.0190（38%）、QUIC 0.0301（60%）：12 跳、RTT 38.4 ms、BDP ≈ 200 分组，2 s 约 52 个 RTT，比 ε 的 36 跳/127 ms 路径有更多时间走出慢启动超调，但仍未到 BDP；丢失 176/173 个队列丢包（10 ms×缩放容量的 GS 缓冲）。
2. **35 s 接触中断（contact）**：TCP goodput 0.0057、QUIC 0.0069，送达率均 1.0。
   - TCP：0.5 s 慢启动后遇间隙，21 次 RTO（2 s 上限退避）、重传率 23.4%；p50 24.2 ms、p95 127.7 ms 说明 **95% 以上的已送达分组是间隙前发出的**，只有不足 5%（p95 与 max 35,009 ms 之间的尾部，即排在中断边 10 ms 缓冲 ≈ 156 kB ≈ 130 包里的那部分）以 ~35 s 时延在间隙后送达；srtt 保持 39.7 ms（RTO 采样跳过重传分组）。
   - QUIC：38 次 PTO（1 s 上限）、重传率 18.7%；p95 = 35.0 s——**大部分分组是在间隙中发出、间隙结束后才送达的**（1443 个唯一分组，p50 22.9 ms 的快速组只占很小比例）。原因：QUIC 在间隙中按 cwnd 受限继续发送（丢包被时间/包的阈值判出后重传），而 TCP 的 RTO 恢复模式在旧数据确认前不发新数据。QUIC 的 srtt 被间隙后到达的 ACK 拉到 **35,022 ms**（QUIC 不做 Karn 过滤，延迟 ACK 直接成为 RTT 样本）；生产中 QUIC 栈会用 idle 重启/最大 RTT 过滤缓解，这里保留了原样。
3. **DTN**：10,417 个 bundle 全部送达（零丢包/重传），时延整体平移 35.02 s（35 s 间隙 + 0.02 s），goodput = 0.0500 满瓶颈。
4. **CBR**：送达率 0.2541（间隙前 0.5 s 通过的 2,604 包 + 中断边缓冲里的 43 包，共 2,647），丢弃 7,770；max 35.02 s 即缓冲里那些包。
5. **resume 变体（间隙后 1.0 s 的恢复）**：
   - TCP：唯一发送从 1,180 增至 **1,688**（间隙后 1 s 内新发 508 包），重传 360；间隙后 RTO 恢复完成、从 cwnd=1 MSS 慢启动，1 s 内（约 26 个 RTT）cwnd 回到 33.7 分组，恢复明显。
   - QUIC：1,443 → **1,457**（仅 14 个新包）；srtt 仍高达 5.4 s（被 35 s 延迟样本污染），时间阈值 `9/8·srtt` 与 `rttvar` 都变大，PTO 靠 1 s 上限硬撑，间隙后主要靠包阈值丢包检测 + 拥塞避免每 RTT +1 MSS，1 s 内几乎没能发出新数据。
   - 前缀数据集的同样对照：tcp 310→361（+51）、quic 310→367（+57），两者接近（该路径 RTT 127 ms，1 s 只有约 8 个 RTT）；说明 resume 的相对排序强烈依赖 RTT 与恢复时的 srtt 状态，不是稳定的协议优势。
   - 机制总结：**长接触间隙后，TCP 用“清空 scoreboard + 1 MSS 慢启动”换来新数据恢复，代价是超时退避；QUIC 用 PTO 保住窗口但（在本抽象下）srtt 被延迟 ACK 拉大、又无 Karn 过滤，恢复更慢。** 真实协议栈的 idle-timeout 重置/最大 RTT 过滤会改变这一排序。

## 5. 验证

- `python3 -m pytest -q` → **28 passed**（引擎未改）。
- 账目：`tcp_contact` 1540 = 1180 唯一 + 360 重传；`quic_contact` 1775 = 1443 + 332；`tcp_resume` 2048 = 1688 + 360；`quic_resume` 1789 = 1457 + 332；DTN/CBR：10,417 = 唯一 = 送达（DTN）/ 2,647 送达 + 7,770 丢弃（CBR）。
- 数据对齐：完整目录 P2 世界 `n_edges = 20,550` 与 `s6_full_10min` 接触表的边数一致；`n_dir = 2·20550 + 2·20·4 = 41,260`。
- 墙钟：build 约 23 s；10 次运行累计约 6 s。

## 6. 限制

1. 每个数据集仍只取一个 OD / 一个间隙（按“间隙 epoch 路径残差最大”自动选择），非分布结论；1,403 个间隙的集成尚未做。
2. resume 只覆盖 TCP/QUIC，间隙后只观察 1.0 s；更长恢复时间与 DTN/CBR 的 resume 未覆盖（计算成本原因）。
3. QUIC 的 srtt 污染是该抽象的真实行为（无 Karn、无 idle 重置），不能直接当作生产 QUIC 的数值；报告已把它作为机制解释而非缺陷。
4. 与 ε 相同：只施加 ISL 边的接触中断，GS 馈电理想；单次确定性；容量缩放如 β。

## 7. 下一步

1. **间隙集成**：对 `s6_full_10min` 的全部 1,403 个间隙（或按 OD 分层抽样）各跑 contact 变体，给出 TCP/QUIC 送达率、DTN 时延的分布；resume 只对部分样本。
2. **L4 真实协议栈回放**：在目标机上用 `tc/netem` 回放本报告的 35 s 间隙与 25 s 间隙，对照 Linux TCP（CUBIC/BBR）与 quiche（尤其是 QUIC 的 idle 重启与 RTT 过滤行为）。
3. **CUBIC/BBR 类拥塞控制**实现与对比；**P2-beta S5/S6 重跑**。

## 8. 复现

```bash
cd P3
python3 -m pytest -q
# prefix（ε 原数据集，含张量 25 s 间隙）
python3 scripts/run_p3_epsilon.py build --dataset prefix && python3 scripts/run_p3_epsilon.py all --dataset prefix
# full（完整 10,532 目录，35 s 间隙）——build 约 23 s
python3 scripts/run_p3_epsilon.py build --dataset full
python3 scripts/run_p3_epsilon.py all --dataset full
python3 scripts/run_p3_epsilon.py aggregate --dataset full
```

产物：`results_epsilon/full/s6_contact_slice.json`、`s6_contact_meta.json`、`runs/<variant>.{summary,row}.json`（10 个）、`epsilon_summary.{csv,json}`；prefix 结果仍在 `results_epsilon/`（现为 10 个变体，新增 `tcp_resume`、`quic_resume`）。
