# P3-theta 阶段报告——ISTN 指标与 L4 真实协议栈回放生成器

日期：2026-12-22　代码版本：`leo_p3 0.3.1` + ISTN 指标字段（新增测试，P3 共 32 项）　状态：ISTN 指标已入引擎；L4 回放脚本已生成并通过 `bash -n` 语法检查（本沙箱无 netns 权限，未在沙箱内执行）

## 1. 目标

按 2026-12 调研的 H1 清单，补上两类“审稿人会要”的东西：

1. **IETF BMWG ISTN 风格的传输指标**（draft-lai-bmwg-istn-transport-01 的关键列）：`transfer_efficiency`、RTT 分位（p50/p90/p95/p99）、`buffer_delay_pct`；
2. **L4 真实协议栈回放生成器**：把一次 K3 切片（含接触间隙）翻译成 `tc netem` + `ip netns` 测试台脚本，供有 root 权限的机器用 Linux TCP（CUBIC/BBR）或 `quiche` 复现实验并对照抽象模型。

## 2. ISTN 指标（`leo_p3/transport_engine.py`）

### 2.1 实现

- 每个路径在每个 ACK 上记录 RTT 样本（毫秒）到 `path.rtt_samples`：
  - TCP：`on_ack_tcp` 中累计 ACK 前进、且被确认的是非重传分组时，`rtt = now − rec.t_sent`（沿用 Karn 规则）；
  - QUIC/MPQUIC：`on_ack_wire` 中最大新确认 `wire` 为非重传时，`rtt = now − rec.t_sent`（QUIC 不做 Karn 过滤，与 RFC 9002 一致）。
- 每流输出新增字段（`summary["flows"][i]`）：
  - `transfer_efficiency = 1 − retransmissions / sent_packets_total`（= `1 − retransmission_ratio`）；
  - `rtt_samples`（样本数）、`rtt_ms_mean`、`rtt_min_ms`（观测最小值，作为 baseline RTT 的近似）、`rtt_ms_p50/p90/p95/p99`；
  - `buffer_delay_pct = 100·(mean RTT − min RTT) / min RTT`（RFC 6349 式“测试期间 RTT 相对基线的增幅”；草案建议逐秒基线再平均，这里用全程最小 RTT 作单点基线，属简化）。
- 每路径输出同步新增 `rtt_samples` 与 `rtt_ms_p50/p90/p95/p99`；DTN 无 ACK → `rtt_samples = 0`、`buffer_delay_pct = 0`、`transfer_efficiency = 1`。

### 2.2 在 S1 maxdemand 切片上的抽样（cap_scale 1e-3，active 1.5 s，pacing 开，无中断）

| 协议 | transfer_efficiency | rtt_min ms | rtt p50 | p90 | p95 | p99 | 样本数 | buffer_delay_pct |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| tcp | 0.955 | 36.79 | 36.96 | 36.99 | 37.97 | 46.77 | 2,466 | 1.08% |
| quic | 0.967 | 36.79 | 36.79 | 39.91 | 48.03 | 52.14 | 5,324 | 3.05% |

解读：基准 RTT 36.8 ms = 2×18.1 ms 传播；两种协议的中位 RTT 都贴近基线（队列小），但 p95/p99 尾部显示 QUIC 因逐包 ACK 有更多样本、尾部更厚（p99 52 ms vs 46.8 ms）；`buffer_delay_pct` 1–3% 对应 10 ms 缓冲、瓶颈 57 Mbps 下的轻队列（BDP 约 1 ms 缓冲预算量级）。这组指标可直接进 PD 的结果表与 Figure。

### 2.3 测试

`tests/test_transport_engine.py::test_istn_metrics_present_and_consistent`：QUIC 在 1 Gbps/10 ms RTT、50 包缓冲下 `rtt_samples>10`、`rtt_ms_p50≈10 ms`、分位单调、`rtt_min≤rtt_mean`、`transfer_efficiency == 1 − retransmission_ratio`、`buffer_delay_pct≥0`；DTN 为 0 样本、0 缓冲时延、`transfer_efficiency=1`。P3 共 **32 passed**。

## 3. L4 回放生成器（`scripts/l4_replay_gen.py`）

### 3.1 用法

```bash
cd P3
python3 scripts/l4_replay_gen.py \
    --slice results_beta/slices/s1_maxdemand.json --cap-scale 1e-3 \
    --gap 0.25 --gap-start 0.5 --active 2.0 \
    --outdir results_l4_replay/s1_maxdemand_gap0.25
```

写出：

| 文件 | 作用 |
|---|---|
| `manifest.json` | 逐跳缩放参数：`rate_kbit`（残差速率）、`delay_ms`（传播）、`limit_pkts`（= buffer_ms×cap_eff/8/1200 的包数）、总单向时延、outage 跳号与时间窗 |
| `setup.sh` | 建 `N+1` 个 network namespace（发送端 `leo_n0` … 接收端 `leo_nN`），逐跳 veth（`10.0.{i}.0/30`），中转 ns `ip_forward=1`，给每跳 egress 挂 `tc netem rate … delay … limit …`，反向口只加传播时延（ACK） |
| `outage.sh` | 在 `GAP_START` 后把指定跳 egress 的 netem 改为 `loss 100%`、`GAP_DUR` 后恢复（rate/delay/limit 不变；`--gap 0` 时为空操作） |
| `run.sh` | `outage.sh` 后台 + `iperf3 -C cubic`、`iperf3 -C bbr` 各跑 `ACTIVE` 秒并把 JSON 存盘；附 `quiche-server`/`quiche-client` 等价命令注释 |
| `cleanup.sh` | 删除全部 namespace |

生成结果（s1_maxdemand，7 跳，总单向时延 18.09 ms，outage 在 hop 6 = 出口 GS 边）：hop0 58937 kbit/s / 4.301 ms / 83 包；ISL 跳 176304 kbit/s / ≈1.32 ms / 208 包；hop6 57444 kbit/s / 1.964 ms / 83 包（与 `cap_eff−bg` 缩放、10 ms 缓冲一致）。

### 3.2 在目标机上的执行顺序（需 root）

```bash
cd results_l4_replay/s1_maxdemand_gap0.25
sudo bash setup.sh          # 建 ns + veth + netem
sudo bash run.sh            # iperf3 cubic / bbr（含 0.25 s 中断），结果写 iperf3_*.json
sudo bash cleanup.sh
# 若装了 quiche：
#   sudo ip netns exec leo_n7 quiche-server --listen 10.0.6.2:4433 --cert cert.pem --key key.pem &
#   sudo ip netns exec leo_n0 quiche-client https://10.0.6.2:4433/index.html --cc-algorithm cubic --duration 2
```

### 3.3 已知限制

1. 本沙箱无 `CAP_SYS_ADMIN`（`unshare -n` 失败），**脚本未在沙箱内实跑**；已用 `bash -n` 检查四个脚本语法，网络命名空间/路由/ netem 命令按 iproute2 标准写法生成。首次在目标机运行可能需要按发行版微调（如 `tc qdisc change ... loss 100%` 的写法、sysctl 路径）。
2. 只回放**主路径**（MPQUIC 备用路径未生成）；背景流量折进每跳残差速率（与 K3 切片同一近似）；反向 ACK 只加传播时延、不排队；`netem limit` 以包为单位（`buffer_bytes/1200`）；netem 的 rate 是整形器，与 K3 的 FIFO drop-tail 行为接近但非逐字节等价。
3. `iperf3 -C bbr` 需要内核 `tcp_bbr`；`quiche` 二进制/证书需自备（生成器只写示例命令）。
4. 回放的时间基准：`outage.sh` 的 `sleep` 相对 `iperf3` 进程启动；要精确对齐可先在 `run.sh` 里加固定延迟。

## 4. 下一步

- 在有 root 的机器上执行 L4 回放，把 iperf3/quiche 的吞吐、p95 RTT 与 K3 抽象（同样 gap 窗口）对照，写入 PD 的“抽象 vs 真实栈”小节；
- K3 内再补 CUBIC/BBR 两个拥塞控制抽象（与 Linux 回放同参数对比）；
- 其余 H2：链路预算/Doppler、contact plan+CGR/TEG、15 s 切换模型、实测校准。
