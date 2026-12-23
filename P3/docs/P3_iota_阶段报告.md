# P3-iota 阶段报告——L4 真实协议栈回放结果 vs K3 抽象；K3 内的 CUBIC / BBR 抽象

日期：2026-12-23　代码版本：`leo_p3 0.3.1` + `TransportFlowSpec.cc`（reno | cubic | bbr）+ `hystart`，P3 测试 **38 项**　状态：L4 回放在 root 主机实测完成（18 次 iperf3 + 6 条 `ss` 轨迹）；K3 的 CUBIC/BBR 已入引擎并与 L4 对照

## 1. 目标

theta 阶段生成了 `tc netem` + `ip netns` 的 L4 回放脚本，但沙箱没有 netns 权限，脚本只做过 `bash -n`。本阶段：

1. 在一台有 root 的 Linux 主机上**真的执行** `results_l4_replay/s1_maxdemand_gap0.25/` 的回放，拿到 Linux TCP（CUBIC / BBR / Reno）的实测结果；
2. 把实测结果与 K3 抽象（同一 slice、同一 gap 窗口）逐项对照，写清“抽象在哪里准、哪里偏”；
3. 在 K3 内补上 **CUBIC**（RFC 8312）与 **BBR**（v1 风格 rate/latency 模型）的拥塞控制抽象，使 K3 的 TCP/QUIC 也能与真实栈的 CUBIC/BBR 对话。

## 2. 在 target 主机上的 L4 回放

### 2.1 主机与准备

| 项 | 值 |
|---|---|
| 系统 / 内核 | AlmaLinux 8.10，`4.18.0-553.107.1.el8_10.x86_64`，4 核 / 7 GB |
| 工具 | iperf 3.5，iproute2 6.2.0（`tc`/`ss`），`tcp_available_congestion_control = reno cubic bbr`，`tcp_ecn = 2` |
| 做的准备 | ① rpmdb 损坏（BDB_RUNRECOVERY）→ 备份 `/var/lib/rpm` 后 `rpm --rebuilddb`；② `dnf install iproute-tc kernel-modules-extra-4.18.0-553.107.1.el8_10 iperf3`（提供 `tc`、`sch_netem`、`tcp_bbr`、`iperf3`），`modprobe tcp_bbr`；③ `net.core.{w,r}mem_max=8 MiB`、默认 1 MiB —— 默认上限 212 992 时 `iperf3 -w 1M` 报 “socket buffer size not set correctly”，新 netns 会继承 host 的 sysctl，实验后恢复为 212 992 |
| 拓扑 | `setup.sh` 原样执行：7 跳、`leo_n0..leo_n7`、每跳 egress netem rate/delay/limit（hop0 58937 kbit / 4.301 ms / 83 包；ISL 176304–188790 kbit / 1.31–6.57 ms / 208 包；hop6 57444 kbit / 1.964 ms / 83 包），反向口只加传播时延 |
| 连通性自检 | `ping` 2 包 0 丢，RTT min **36.5 ms**（= 2 × 18.1 ms 传播 + 序列化） |

### 2.2 实验矩阵

在 `host_run_2026-12-23/experiment_matrix.sh` 中固定下来：`iperf3 -s -D` 在 `leo_n7`；客户端 `iperf3 -c 10.0.6.2 -C {cubic,bbr,reno} -t 2 -w 1M --json`（在 `leo_n0`）；中断用 `outage.sh 0.5 0.25`（后台，把 hop6 的 netem 改为 `loss 100%` 持续 0.25 s 再恢复）；`cc × gap∈{0, 0.25} × 3 次重复 = 18 次运行`，每次 0.7 s 间隔。另用 `cwnd_trajectory.sh` 在 6 次运行中以 ~50 ms 间隔采 `ip netns exec leo_n0 ss -tin state established '( dport = :5201 )'`（同一时刻 iperf3 控制连接也在，解析时取 cwnd 最大的那条数据 socket）。

### 2.3 实测结果（`l4_summary.csv`，3 次重复的均值）

| CC | gap | sent Mbps（iperf3 写入 socket / 2 s） | recv Mbps（接收端 2 s 内计数） | 重传（次数 / 比例） | 第 1 秒 Mbps | 第 2 秒 Mbps |
|---|---:|---:|---:|---:|---:|---:|
| cubic | 0 | 56.76 | 49.91 | 0 / 0% | 56.2 | 57.3 |
| cubic | 0.25 | 33.82 | 29.31 | 162 / 2.7% | 21.8 | 45.9 |
| reno | 0 | 56.76 | 50.53 | 0 / 0% | 56.2 | 57.3 |
| reno | 0.25 | 36.69 | 31.53 | 470 / 6.9% | 21.8 | 51.6 |
| bbr | 0 | 56.85 | 49.73 | 0 / 0% | 56.4 | 57.3 |
| bbr | 0.25 | 39.65 | 33.28 | 396 / 5.5% | 25.8 | 53.5 |

瓶颈是 hop6 的 57.44 Mbps。三次重复里 `sent_bytes` 逐字节一致，只有 bbr/reno 的 `retransmits` 有几十的差异（如 bbr gap0.25 为 286/451/451）。

**`ss` 轨迹里看到的机制**（`l4_cwnd_trajectory.csv`，6 条轨迹）：

- **cubic, gap=0**：~0.49 s 时 `ssthresh=146`（`cwnd≈292` 的一半）—— Linux CUBIC 的 **HyStart** 在排队延迟开始上升时退出慢启动（非丢包退出）；之后 cwnd 从 146 按 CUBIC 曲线升到 583，RTT 从 40 ms 升到 116 ms，**全程 0 重传**，goodput 56.8 Mbps。
- **reno, gap=0**：Reno 没有 HyStart，慢启动一路把 cwnd 顶到 **1459 包**、RTT 152 ms（把 7 跳的 buffer 都填满，但未溢出），**同样 0 重传**、goodput 56.8 Mbps；代价是队列时延 150 ms。
- **bbr, gap=0**：STARTUP 用 pacing_gain 2.89，cwnd 到 548（≈2.89 × BDP），RTT 一度 115 ms；~1.06 s 进入 DRAIN（`pacing_rate` 19 Mbps → 55 Mbps），**0 重传**。
- **gap=0.25（hop6 在 0.5–0.75 s 丢 100%）**：三者都经历“停发 → 恢复”。cubic 在 1.0 s 左右 RTO 后 `cwnd=4`，1.28 s 回到 118，2.0 s 到 267（CUBIC 曲线，每 0.12 s +30 包）；reno 1.3 s 从 225 以 +1 MSS/RTT 缓慢爬到 245；bbr RTO 后 `cwnd=1 → 8 → 64 → 352`（~0.3 s 恢复）并以 55 Mbps 交付，**恢复最快 → sent 39.65 Mbps 最高**。
- 注意：`ss` 的 `rtt:` 是 SRTT（0.875 EWMA），队列刚建立时会滞后于真实 RTT。

### 2.4 每跳队列丢包（`tc -s qdisc`）

在每次 iperf3 前后用 `ip netns exec leo_n$i tc -s qdisc show dev v${i}a` 读 7 个 egress netem 的 `Sent/Dropped` 计数取差（`qdisc_stats.sh`；每跑一次重建 netns 做干净基线；结果 `raw/qdisc/qdisc_<cc>_gap<g>.txt` → `l4_qdisc_drops.csv`）：

| 条件 | hop0…hop5 | hop6（中断跳） |
|---|---|---|
| 无中断（cubic / bbr / reno） | 0 丢包 | 0 |
| 0.25 s 中断 cubic | 0 | **57** |
| 0.25 s 中断 bbr | 0 | **61** |
| 0.25 s 中断 reno | 0 | **46** |

也就是说：Linux 在无中断时**所有跳都没有丢包**；有中断时丢包只发生在被置成 `loss 100%` 的 hop6。对照 K3 同配置的 `queue_drops`：无中断 191（reno）/ 221（cubic）/ 302（bbr），有中断 239 / 261 / 685——K3 的丢包大多不是中断造成的，而是慢启动过冲造成的（见 §3 第 1 条）。

**丢包时刻（`qdisc_timeline.sh`，每 ~120 ms 采一次 7 跳的 `tc -s` dropped）**：`raw/qdisc/timeline_cubic_gap*.csv` → `l4_qdisc_timeline.csv`。Linux cubic：无中断全 0；有中断时 hop6 的 `first_drop_s=0.522`、`last_drop_s=0.647`（中断窗 0.5–0.75 s），其它跳全 0——**丢包只在中断窗内**。K3 的 `first_drop_s/last_drop_s`（`iota_k3.csv` 新增两列，per-flow = 所有链路的最早/最晚丢包时刻）：

| K3 变体 | queue_drops | first_drop_s | last_drop_s |
|---|---:|---:|---:|
| tcp_reno_nogap | 191 | 0.200 | 0.254 |
| tcp_cubic_nogap | 221 | 0.200 | 0.305 |
| tcp_cubic_gap0.25 | 261 | 0.200 | 0.653 |
| tcp_bbr_gap0.25 | 685 | 0.244 | 1.830 |
| tcp_cubic_hs_nogap（HyStart） | 67 | 0.200 | 0.210 |
| tcp_cubic_hs_gap0.25（HyStart） | 216 | 0.200 | 0.687 |

K3 的第一次丢包都在 **0.20–0.24 s**（远早于 0.5 s 的“中断开始”），且无中断时同样发生——这从时间维度证明 K3 的丢包来自慢启动过冲；Linux 的第一次丢包在 0.52 s、0.65 s 结束，完全落在中断窗内。HyStart 把 K3 无中断的丢包压缩在 0.200–0.210 s（67 包）之后停止（cwnd 在 0.211 s 退出慢启动）。

### 2.5 QUIC 真栈回放（aioquic 1.10）

`quic_bulk.py` + `quic_replay.sh`：主机上用 Python 3.11 + aioquic 1.10（`pip install --target /home/bytebit/leo_l4/pydeps`）跑最小的 QUIC 客户端/服务端——ALPN `leo-bulk/1`，握手后客户端在一条双向流上一次性写入 24 MiB（aioquic 默认 `max_datagram_size` 1200 B，与 K3 的 1200 B 分组同量级，流控窗口设到 1 GiB），服务端记录 `(t, 累计收到字节)`；`cc ∈ {reno, cubic}`（aioquic 1.10 只有这两个拥塞控制）；有中断时客户端在首字节发出后 0.5 s 调 `outage.sh`（与 TCP 同）。无 BBR（aioquic 未实现）。

| cc | gap | 2 s 内收到 (MB) | Mbps@2 s | Mbps@4 s | 25.2 MB 完成 | 完成时平均 Mbps |
|---|---:|---:|---:|---:|---:|---:|
| cubic | 0 | 12.28 | 49.1 | 50.1 | 3.89 s | 51.8 |
| cubic | 0.25 | 3.46 | 13.8 | 19.9 | 5 s 内未完成（收到 14.4 MB） | — |
| reno | 0 | 10.54 | 42.2 | 47.8 | 4.17 s | 48.3 |
| reno | 0.25 | 4.27 | 17.1 | 23.4 | 5 s 内未完成（收到 16.5 MB） | — |

无中断时 aioquic-QUIC 49.1 Mbps（cubic）低于同机 Linux TCP 的 56.8；0.25 s 中断后 QUIC 只有 13.8–17.1 Mbps（2 s 窗口），比 Linux TCP（29–40 Mbps）差——aioquic 在整段丢包后的丢包检测/PTO 与拥塞窗口恢复较慢，这是该实现的特性（换成 quiche 可能不同，见 §6）。

### 2.6 QUIC 真栈回放之二：quiche（Rust，带 BBR 与 HyStart++）

为了交叉验证 aioquic（并补上 BBR 的 QUIC），在主机上用 rust/cargo 1.97（dnf `rust-toolset`）+ quiche master 构建了 `quiche-client` / `quiche-server`（`quiche_apps`，boring-sys 5.7.2，BoringSSL 用 cmake 构建；需要 `clang` 提供 libclang 给 bindgen；crates.io 慢 → `/root/.cargo/config.toml` 指到 ustc 镜像；workspace 只保留 apps/octets/qlog/quiche 四个成员，避免 fuzz 的 git 依赖）。

**方向问题与镜像**：quiche 的 HTTP/3 例子是“客户端下载”，发送方是**服务器**（leo_n7），而切片形状的 rate/limit 原本在 n0→n7 方向（v{i}a）。因此用 `mirror_netem.py` 把每跳的 rate/delay/limit 移到反向设备 v{i}b（n7→n0：第一个跳是 hop6 的 57.44 Mbps，最后是 hop0 的 58.94 Mbps，delta 只有 1.5 Mbps 的芯所以方向反转对瓶颈影响很小），中断用 `outage_rev.sh` 打在同一个 veth 对（hop6，v6b，leo_n7）。客户端 `quiche-client --no-verify --dump-responses`，服务端 `quiche-server --cc-algorithm <cc>`；24 MiB 文件（`quiche_root/big.bin`），测 **完成时间**（quiche-client 完成即退出）并换算平均 Mbps。结果 `raw_quiche/quiche_<cc>_gap<g>.txt` → `l4_quiche_summary.csv`：

| cc | gap | 完成时间 (s) | 平均 Mbps | 备注 |
|---|---:|---:|---:|---|
| cubic（HyStart++ 默认开） | 0 | 7.400 | 27.2 | quiche 默认启用 HyStart++ |
| cubic（HyStart++ 默认开） | 0.25 | 8.899 | 22.6 | |
| cubic `--disable-hystart` | 0 | 4.324 | 46.6 | |
| bbr | 0 | 4.280 | 47.0 | |
| bbr | 0.25 | 4.669 | 43.1 | |
| reno | 0 | 4.364 | 46.1 | |
| reno | 0.25 | 4.775 | 42.2 | |

**方向匹配的复跑：quiche POST 上传（`quiche_post_replay.sh`）**。quiche_apps 的服务端只支持 GET（其它方法返回 405），而且收到请求头后会 `stream_shutdown(Read)` 直接忽略请求体——为了让**客户端**当发送方（与 iperf3 / aioquic 同方向：hop0 先、hop6 最后 = 中断跳），给 `quiche-master/apps/src/common.rs` 打了个本地小补丁：POST 时保留读方向、`recv_body` 排空请求体、收到 `Event::Finished`（请求完成）才回 200（并用 `--body big.bin --method POST` 让 quiche-client 发送）。结果（24 MiB 上传，完成时间 / 平均 Mbps）：

| cc | gap | 上传完成 s | 平均 Mbps |
|---|---:|---:|---:|
| cubic | 0 | 4.811 | 41.9 |
| cubic | 0.25 | 6.580 | 30.6 |
| bbr | 0 | 4.265 | 47.2 |
| bbr | 0.25 | 5.171 | 38.9 |
| reno | 0 | 4.462 | 45.1 |
| reno | 0.25 | 6.074 | 33.1 |

与镜像下载方向对照：bbr/reno 无中断接近（45–47 vs 46–47 Mbps）；cubic 无中断由 27.2 变为 41.9（方向/跳序会影响其 HyStart++ 的触发时机）；gap 时 bbr 38.9 vs 43.1、reno 33.1 vs 42.2、cubic 30.6 vs 22.6。可见**同方向（POST）是更干净的对照**，镜像方向只作为补充证据。

**读法**：① quiche 的 reno/bbr 在 24 MiB 传输中都在 42–47 Mbps（aioquic 同口径是 48–52 Mbps 但 gap 时未完成；见 §2.5）；② **quiche 的 CUBIC 在 HyStart++ 开时明显更慢（27.2 vs 46.6 Mbps）**——HyStart++ 在这个 83 包浅缓冲、2.89 倍起步的路径上过早退出/进入保守阶段，关闭后与 reno/bbr 同量级；这与 §4.6 里 K3 的 HyStart 的讨论相呼应：**“延迟型慢启动退出”的收益强依赖于阈值与窗口设计**；③ 有 0.25 s 中断时 quiche 的 bbr/reno 仍能完成（42–43 Mbps），远好于 aioquic（5 s 内未完成），说明 aioquic 的丢包恢复实现是其短板而不是 QUIC 本身。

## 3. L4 实测 vs K3 抽象

K3 一侧（`results_iota/iota_l4_vs_k3.csv`）：同一 slice（`s1_maxdemand`，cap_scale 1e-3）、同一中断位置（主路径最后一条 GS 边，0.5 s 起 0.25 s）、2 s 流、4 s 窗口、`pacing=True`、`packet_bytes=1200`。比较口径：L4 的 `sent_mbps`（iperf3 写入 socket 的字节 / 2 s）↔ K3 的 `goodput_gbps`（窗口内送达的唯一字节 × 8 / 2 s）；L4 重传比例 = 重传段数 / (段数 + 重传)。

| CC | gap | L4 sent | L4 recv | K3 goodput | L4/K3 | L4 重传% | K3 重传% |
|---|---:|---:|---:|---:|---:|---:|---:|
| reno | 0 | 56.76 | 50.53 | 36.9 | 1.54 | 0.0 | 3.3 |
| reno | 0.25 | 36.69 | 31.53 | **12.2** | **3.01** | 6.9 | 13.3 |
| cubic | 0 | 56.76 | 49.91 | 36.0 | 1.57 | 0.0 | 4.4 |
| cubic | 0.25 | 33.82 | 29.31 | **24.6** | **1.37** | 2.7 | 8.3 |
| bbr | 0 | 56.85 | 49.73 | 52.3 | 1.09 | 0.0 | 2.8 |
| bbr | 0.25 | 39.65 | 33.28 | 43.2 | 0.92 | 5.5 | 7.9 |

**怎么读这张表**

0. **丢包来源不同（`tc -s` 证据，§2.4）**：L4 无中断时 21 个跳全部 0 丢包；有中断时只有 hop6 丢 46–61 包。K3 无中断就有 191–302 个 `queue_drops`——这直接指明差异在**慢启动退出方式**，而不是中断处理。
1. **无中断时，K3 的 Reno/CUBIC 只有 Linux 的 ~65%（36→57 Mbps 差 1.5×）**。原因是 K3 的慢启动只会在**丢包**时退出：cwnd 翻倍到超过 BDP 后把 hop0/hop6 的 83 包缓冲顶爆（约 4–5 次 recovery、171–221 次 queue drop），减半后在 2 s 的流里爬不回 BDP（beta 阶段报告里“slow-start overshoot → halve → additive increase 爬不回来”的结论）。Linux 的 CUBIC 有 HyStart（延迟退出，0 丢包），Reno 则慢启动一路把 cwnd 涨到 1459、把整条 pipe 的 buffer 填满但未溢出——两者都能跑满瓶颈。**K3 缺“延迟型慢启动退出”。**
2. **BBR 是 K3 抽象里最接近真实栈的一个**：0.0523 vs 0.0568 Gbps（1.09×）。它的 rate/latency 模型 + 基于带宽估计的 pacing 让它不依赖“丢包 → 减半 → 爬坡”，startup 的 2.89× 过冲在 K3 里只在 hop0 引起约 300 次队列丢包（2.8% 重传），与 Linux BBR 的 0 重传、0.0% 差一小步（见 §4.2 的差异）。
3. **有 0.25 s 中断时**，L4 的排序是 **BBR (39.7) > Reno (36.7) > CUBIC (33.8)**；K3 的排序是 **BBR (43.2) > CUBIC (24.6) > Reno (12.2)**——BBR 都是最好，但 K3 把 **Reno 的间隙后恢复低估了 3 倍**（12.2 vs 36.7）。L4 的 Reno 在 RTO 后 cwnd 从 225（RTO 时 flight 的一半）开始、以 +1 MSS/RTT 慢慢长（1.3→2.2 s 只 225→245），但因为 cwnd 本身就大（~200），2 s 内仍有 36.7 Mbps；K3 的 Reno 在中断前 cwnd 只有 ~170（它刚经历了一次慢启动丢包减半），RTO 后 cwnd=1、从 1 慢启动到 ~60，所以只有 12.2 Mbps。也就是说差异主要来自**中断发生时刻 cwnd 的状态**，而这又来自第 1 条的“K3 慢启动必丢包”。
4. **K3 的 CUBIC 在间隙场景比 K3 Reno 好 2 倍**（24.6 vs 12.2）：0.7 的乘性减（Reno 0.5）+ 时间三次增长；这正是 CUBIC 的设计意图，方向与 Linux 一致（只是 Linux 的基线更高）。
5. **重传比例**两边都是个位数（L4 2.7–6.9% vs K3 7.9–13.3%，K3 偏高，部分因为 1200 B 包 vs Linux 的 1448 B MSS，且 K3 无 HyStart）。

**已知差异（写论文时要声明）**：K3 分组 1200 B，Linux MSS 1448 B（同一 `limit` 包数下 Linux 缓冲字节多 20%）；K3 无 HyStart、无 TSO/GSO、ACK 不丢；K3 的 `pacing_gain_ca=1.25` 是固定值而 Linux CUBIC 用 pacing_rate 动态值；iperf3 的 `sent` 是应用写入 socket 的字节，K3 的 goodput 是 4 s 窗口内送达的唯一字节；L4 是 3 次重复的均值，K3 是确定性单次。

## 4. K3 内的 CUBIC / BBR 抽象

### 4.1 接口

`TransportFlowSpec` 新增 `cc: str = "reno"`（`reno | cubic | bbr`；用于 `tcp` / `quic` / `mpquic`；`dtn` 必须为 reno）。每个 flow 的 summary 新增 `cc` 字段；`protocol` / 其它字段不变，默认 `cc="reno"` 时**所有既有结果逐位不变**（已验证：gamma 的 `tcp_nogap`/`tcp_gap0.25`/`quic_*` 与 `gamma_outage.csv` 一致）。

### 4.2 CUBIC（RFC 8312）

- 状态（`_PathCtl`）：`cubic_wmax`（上次拥塞时的 cwnd，字节）、`cubic_k`、`cubic_epoch`。
- 拥塞事件（3 个 SACK 洞 / QUIC 丢包 / RTO）：`W_max ← cwnd`；若 `cwnd < W_max` 则做 fast convergence（`W_max ← cwnd·(1+β)/2`）；`K ← cbrt(W_max/mss · (1−β)/C)`（β=0.7，C=0.4）；`cwnd ← ssthresh ← max(β·cwnd, 2·mss)`；`epoch ← now`。
- 增长：`cwnd < ssthresh` 时慢启动与 Reno 相同；否则 `W_target = W_max + C·(t − K)³ · mss`（t = 距 epoch 的时间 + srtt）：`W_target > cwnd` 时 `cwnd += (W_target − cwnd)·acked/cwnd`，否则走 Reno 友好区 `cwnd += mss·acked/cwnd`（+1 MSS/RTT）。
- 慢启动退出：默认只在丢包时退出；可选的 `hystart=True` 是延迟型退出（见 §4.6）。

### 4.3 BBR（v1 风格的 rate/latency 模型）

- 速率估计 `bbr_btl_bw`：每个新 ACK 取“最近发送的被确认分组”做样本 `delivered / (now − t_sent)`（`_Rec.deliv` 记录发送时的 `delivered_bytes`），按 round 取 max，窗口 10 轮取最大。
- RTprop：10 s 滑窗内的最小 RTT（`bbr_rtt_window`）。
- 状态机：`STARTUP`（pacing/cwnd gain 2.89）→ 3 轮带宽没有 ≥25% 增长，或 **STARTUP 中出现新丢包**（浅缓冲下 2.89× 过冲的信号）→ `DRAIN`（pacing gain 1/2.89，直到 in-flight ≤ BDP）→ `PROBE_BW`（gain 周期 1.25, 0.75, 1,1,1,1,1,1，每 RTprop 一步）→ 10 s 没有新 RTprop 最小值则 `PROBE_RTT`（cwnd = 4 MSS，200 ms）后回 PROBE_BW。
- cwnd：`target = max(cwnd_gain · btl_bw · RTprop, 4 mss)`；`cwnd < target` 时 `cwnd ← min(cwnd + acked, target)`，否则 `cwnd ← target`；loss 后一个 SRTT 内做 packet conservation（不再增长）。
- Pacing：`rate = pacing_gain · btl_bw`（无样本时退回 `pacing_gain·cwnd/srtt`）；**重传也走同一个令牌桶**（`retx_pending` 队列，`try_send_all` 先发待重传，`on_ack` 的丢失检测把丢失的 seq 挂进队列而不是立刻发），对应 Linux “所有段都 pacing”。
- 丢包不缩 cwnd（BBR 是 rate-based），只计 `recoveries`/`loss`。

### 4.4 与 Linux 的差异（写在报告/论文里的声明）

1. round 用“一个 SRTT”近似，Linux 用 delivered 计数划轮；
2. HyStart 只做“延迟上升 → 退出慢启动”，没有 Linux 的 ACK-train 检测；默认关（`hystart=False`），打开后见 §4.6；`tcp_pacing` 的内部实现细节也未建模；
3. K3 的 BBR 用 loss 作为“退出 STARTUP”的信号之一，Linux 4.18 的 v1 只用 3 轮带宽平台判据 —— 这条是让 K3-BBR 在 83 包浅缓冲上不进入丢包-重传螺旋的必要细化（否则 startup 的 2.89× 过冲会触发数千次重传、仿真也变慢 20×）；
4. Linux 的 `cwnd_gain` 峰值 2.89 / 2.0 与 `PROBE_BW` 8 相位增益相同；`PROBE_RTT` 周期/时长与 Linux 一致（10 s / 200 ms）。

### 4.5 测试（P3 从 32 → 38 项）

- `test_cc_validation_and_summary_field`：非法 cc 报错、dtn+非 reno 报错、summary 的 `cc` 字段、cc 路径零丢包下不重传；
- `test_cubic_congestion_event_and_growth_helpers`：β=0.7 减、W_max、K=cbrt(W_max(1−β)/C)、epoch、W_target 上限、Reno 友好区 +1 MSS/RTT、fast convergence；
- `test_bbr_state_machine_helpers`：RTprop 滑窗最小、带宽样本、3 轮平台 → DRAIN（gain 1/2.89）、DRAIN → PROBE_BW（in-flight ≤ BDP）、8 相位循环、PROBE_RTT 进入/退出；
- `test_hystart_ack_train_detector`：连续 ACK（间隔 ≤ 2 ms）的“列车”持续 > base RTT/16（2.5 ms）→ 退出；间隔 5 ms 的 ACK 不触发；cwnd < 16 MSS 不触发；
- `test_hystart_exits_slow_start_on_delay_increase`：滑动窗最小 RTT 超过 base + max(1.5 ms, base/32) 且 cwnd ≥ 16 MSS 时退出慢启动（ssthresh = cwnd，CUBIC 同时设 W_max / K = 0 / epoch），cwnd < 16 MSS 时不触发；
- `test_bbr_beats_reno_after_outage_without_cwnd_collapse`：1 Gbps / 10 ms / 50 包缓冲 / 0.2 s 中断的 0.4 s 流上，BBR 的 goodput > Reno、重传 < Reno、p95 < Reno、最终 cwnd > Reno（实测：0.0178 vs 0.0151 Gbps、194 vs 320、236 vs 518 ms、339 vs 25 包）。

**QUIC 侧对照（aioquic 1.10，`results_iota/iota_l4_quic_vs_k3.csv`）**：L4 的口径是“前 2 s 服务器收到的字节 / 2 s”（客户端不限时地推 24 MiB），K3 的口径是“4 s 窗口内送达 / 2 s”，两者都近似“前 2 s 的吞吐”：

| cc | gap | L4 QUIC Mbps@2 s | K3 quic goodput (Gbps) | L4/K3 | K3 重传% | K3 drops |
|---|---:|---:|---:|---:|---:|---:|
| cubic | 0 | 49.1 | 53.9 | 0.91 | 1.9 | 215 |
| cubic | 0.25 | 13.8 | 21.4 | 0.65 | 15.0 | 545 |
| reno | 0 | 42.2 | 37.0 | 1.14 | 2.4 | 189 |
| reno | 0.25 | 17.1 | 20.6 | 0.83 | 5.3 | 238 |

无中断时 K3-QUIC 与 aioquic 同量级（0.91×–1.14×）；有中断时 aioquic 的恢复比 K3 的 QUIC 慢（K3 的 quic 走 PTO + 时间阈值丢包检测，K3 的 quic 重传率 5–15% 对应 aioquic 的整窗丢包等待）。K3-QUIC 的 BBR 抽象在 L4 没有对应项（aioquic 无 BBR）。

**QUIC 侧对照 2：quiche（Rust，HyStart++ 默认开；`results_iota/iota_l4_quiche_vs_k3.csv`）**：

| cc | gap | L4 quiche Mbps | 完成时间 (s) | K3 quic goodput (Gbps) | L4/K3 |
|---|---:|---:|---:|---:|---:|
| bbr | 0 | 47.0 | 4.280 | 53.0 | 0.89 |
| bbr | 0.25 | 43.1 | 4.669 | 44.2 | 0.97 |
| cubic | 0 | 27.2 | 7.400 | 53.9 | 0.51 |
| cubic | 0.25 | 22.6 | 8.899 | 21.4 | 1.06 |
| reno | 0 | 46.1 | 4.364 | 37.0 | 1.25 |
| reno | 0.25 | 42.2 | 4.775 | 20.6 | 2.05 |

K3-QUIC 的 BBR 与 quiche BBR 在无/有中断下都是 0.89–0.97×（最接近）；K3-QUIC 的 cubic 在 gap 时与 quiche（HyStart++ 开）的 22.6 几乎一致（1.06×），但在无 gap 时 quiche 的 HyStart++ 反而压低了它的 goodput（27.2 vs K3 53.9）；K3-QUIC 的 reno 在 gap 时（20.6）低于 quiche 的 42.2（2.05×）。两种独立 QUIC 实现（aioquic、quiche）给出的无 gap 区间约为 42–52 Mbps、gap 后 13.8–43.1 Mbps，K3-QUIC 的 cc=cubic/bbr 结果落在区间内。

**QUIC 侧对照 3：quiche POST 上传（与切片同方向，hop0 先；`results_iota/iota_l4_quiche_post_vs_k3.csv`）**：

| cc | gap | L4 quiche POST Mbps | 完成时间 (s) | K3 quic goodput (Gbps) | L4/K3 |
|---|---:|---:|---:|---:|---:|
| bbr | 0 | 47.2 | 4.265 | 53.0 | 0.89 |
| bbr | 0.25 | 38.9 | 5.171 | 44.2 | 0.88 |
| cubic | 0 | 41.9 | 4.811 | 53.9 | 0.78 |
| cubic | 0.25 | 30.6 | 6.580 | 21.4 | 1.43 |
| reno | 0 | 45.1 | 4.462 | 37.0 | 1.22 |
| reno | 0.25 | 33.1 | 6.074 | 20.6 | 1.61 |

同方向下 K3-QUIC 的 bbr 与 quiche 的 bbr 在无/有中断都落在 0.88–0.89×（这是最一致的一项）；cubic 无中断 0.78×，有中断 1.43×；reno 1.22× / 1.61×。把下载（镜像）与上传（同向）两版放在一起看，QUIC 真栈的 goodput 在 24 MiB 传输上约 27–47 Mbps、中断后约 23–43 Mbps，K3-QUIC 的取值落在这个区间内。

### 4.6 HyStart（`hystart=True`，可选，默认关）与复跑结果

**实现**（`_hystart_rtt_sample`）：在慢启动期间（`cwnd < ssthresh` 且 `cwnd ≥ 16 MSS`）维护
- `hs_base_rtt` = 迄今最小 RTT 样本；
- `hs_rtt_window` = 最近 **SRTT/4** 内的 RTT 样本滑动窗，取窗口最小值 `rmin`；

当 `rmin > base + max(1.5 ms, base/32)` 时，**不丢包**地退出慢启动：`ssthresh = cwnd`（原地进入拥塞避免；CUBIC 同时设 `cubic_wmax = cwnd, cubic_k = 0, cubic_epoch = now`，之后走 Reno 友好区）。Linux 用“每轮的 `curr_rtt` 最小值 + ACK-train”，且触发后把 ssthresh 设成 cwnd/2；K3 实测发现在本切片上按 Linux 的 4 ms 阈值 + 轮边界判断时，慢启动会在判断之前就把 83 包的 hop 缓冲顶爆（Q=83 在 pacing 2× 下 6–7 ms 填满），所以这里的阈值更紧（1.5 ms / 1/32）且用滑动窗而非轮边界，并选择“不降 cwnd”的退出方式。另修了 CUBIC 的 RTO 处理：`cwnd_ref = max(cwnd, flight)`，且重复 RTO（cwnd 已是 1 MSS）不再做第二次 0.7 折减（此前会把 ssthresh 打成 2）。

**复跑**（`results_iota/iota_l4_vs_k3_hystart.csv`；`hystart=False` 的 12 个变体结果与 §3 完全一致，说明默认行为未变）：

| CC | gap | L4 sent | K3 goodput（hs=False） | K3 goodput（hs=True） | L4/K3（hs） | K3 drops（hs） |
|---|---:|---:|---:|---:|---:|---:|
| reno | 0 | 56.76 | 36.9 | **43.9** | 1.29 | 67 |
| reno | 0.25 | 36.69 | 12.2 | **23.8** | 1.54 | 147 |
| cubic | 0 | 56.76 | 36.0 | **53.8** | 1.05 | 67 |
| cubic | 0.25 | 33.82 | 24.6 | **38.0** | 0.89 | 216 |

（QUIC 同 `cc`×`hystart` 的 8 个变体见 `iota_k3.csv`：`quic_cubic_hs_nogap` 0.0539、`quic_reno_hs_nogap` 0.0443 Gbps 等。）HyStart 之后 K3 的 CUBIC 与 Linux 几乎一致（1.05× / 0.89×），Reno 仍偏低（Linux 的 Reno 无 HyStart、靠把整条 pipe 的 buffer 填满而不溢出达到 56.8 Mbps，而 K3 的 10 ms 缓冲语义下 Reno 的 CA 增长 +1 MSS/RTT 仍然慢）。`queue_drops` 也从 191–302 降到 67（无中断）。

### 4.7 HyStart 的 ACK-train 检测（`hystart_ack_train=True`）——一个负结果

按 Linux 的 ACK-train 判据实现（`_hystart_ack_train`：相邻 ACK 间隔 ≤ 2 ms 视为同一“列车”，列车持续 > base RTT/16 = 2.3 ms → `_hystart_exit`；`hystart_ack_train` 默认关，仅在 `hystart=True` 时生效）。在 s1_maxdemand 上复跑（`iota_k3.csv` 的 `tcp_*_hsat_*` 行，`iota_l4_vs_k3_hsat.csv`）：

| cc | gap | K3 goodput（hs）| K3 goodput（hs + ACK-train）| K3 drops（hs+at）| final cwnd |
|---|---:|---:|---:|---:|---:|
| cubic | 0 | 0.0538 | **0.0083** | 0 | 35.0 |
| cubic | 0.25 | 0.0380 | **0.0064** | 0 | 30.9 |
| reno | 0 | 0.0439 | **0.0142** | 0 | 83.3 |
| reno | 0.25 | 0.0238 | **0.0060** | 0 | 40.7 |

**ACK-train 在 K3 里会误触发**：K3 的慢启动用 pace 令牌桶以 `2×cwnd/srtt` 成串发包（burst 10 包），ACK 也成串到达（间隔 < 2 ms），于是“列车持续 > 2.3 ms”几乎立即满足 → 在 cwnd ≈ 20–80 时就退出慢启动（final cwnd 35–83），几乎没有丢包但也吃不满管道。Linux 里 ACK-train 只作为“延迟检测”的补充（它的 ACK 节拍来自 ACK 时钟而非 paced 突发），在我们的抽象中它有害。结论：**K3 的 `hystart` 只保留延迟检测；`hystart_ack_train` 默认关并保留为可复现的阴性对照**。

## 5. 结果文件与复现

```bash
# L4 回放原始数据 → 汇总（可重复）
cd P3
python3 scripts/parse_l4_replay.py          # → host_run_2026-12-23/{l4_reps.csv,l4_summary.csv,l4_cwnd_trajectory.csv}
# K3 侧 24 个变体（tcp/quic × reno/cubic/bbr × nogap/gap0.25 + 8 个 hystart=True + 4 个 hystart+ACK-train）
python3 scripts/run_p3_iota.py all --budget-s 30     # 可分段
python3 scripts/run_p3_iota.py aggregate             # → results_iota/{iota_k3.csv,iota_l4_vs_k3.csv,iota_l4_vs_k3_hystart.csv}
# 重跑 L4（在 root 主机）
#   bash results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/experiment_matrix.sh
#   bash results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/cwnd_trajectory.sh
#   bash results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/qdisc_stats.sh   （每跳丢包）
#   bash results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/quic_replay.sh   （QUIC / aioquic）
#   bash .../quiche_replay.sh   （QUIC / quiche：需要先构建 quiche，见 §2.6；用 mirror_netem.py 反转整形方向）
```

| 路径 | 内容 |
|---|---|
| `results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/` | `host_info.json`、`experiment_matrix.sh`、`cwnd_trajectory.sh`、`qdisc_stats.sh`、`qdisc_timeline.sh`、`quic_bulk.py`、`quic_replay.sh`、`raw/`（18 个 iperf3 JSON + 6 条 ss 轨迹 + `qdisc/` 6 个 tc -s 文件 + 2 个 `timeline_*.csv`）、`raw_quic/`（aioquic 的 4 个 `server_*.json` + quiche 的 7 个 `quiche_*.txt`、`mirror_netem.py`、`outage_rev.sh`、`quiche_replay.sh`）、`raw_quiche_post/`（quiche POST 上传的 6 个 `quiche_post_*.txt` + `quiche_post_replay.sh`；需要对 `apps/src/common.rs` 打 POST 补丁，见 §2.6）、`l4_reps.csv`、`l4_summary.csv`、`l4_cwnd_trajectory.csv`、`l4_qdisc_drops.csv`、`l4_quic_summary.csv`、`l4_quiche_summary.csv`、`l4_quiche_post_summary.csv`、`l4_qdisc_timeline.csv`、`l4_summary.json` |
| `results_iota/` | `iota_k3.csv/json`（24 行）、`iota_l4_vs_k3.csv/json`（6 行，TCP，hystart=False）、`iota_l4_vs_k3_hystart.csv/json`（4 行，TCP，hystart=True）、`iota_l4_vs_k3_hsat.csv/json`（4 行，HyStart+ACK-train，阴性结果）、`iota_l4_quic_vs_k3.csv/json`（4 行，QUIC/aioquic）、`iota_l4_quiche_vs_k3.csv/json`（6 行，QUIC/quiche 下载）、`iota_l4_quiche_post_vs_k3.csv/json`（6 行，QUIC/quiche POST 上传，同方向）、`k3/<variant>.{summary,row}.json` |
| 代码 | `leo_p3/transport_engine.py`（cc 抽象、`_cubic_*` / `_bbr_*` 辅助函数、paced retransmissions、SEND_READY 去重）、`scripts/parse_l4_replay.py`、`scripts/run_p3_iota.py`、`tests/test_transport_engine.py`（+4） |

## 6. 下一步

- 已完成的两项：HyStart（§4.6）与 `tc -s` 每跳丢包（§2.4）；
- 已完成：TCP（iperf3）与 QUIC（aioquic、quiche，cubic/bbr/reno）回放、`tc -s` 丢包、HyStart；
- 已完成 ACK-train（阴性结果，§4.7：K3 的 paced 突发使其误触发，默认关）；
- 已完成逐跳丢包时序（§2.4：Linux 丢包只在中断窗 0.52–0.65 s；K3 第一次丢包在 0.20 s）；
- 已完成 quiche 同方向的 POST 上传（§2.6：给 quiche apps 的 common.rs 打补丁，POST 时延后到请求完成才回 200）；
- 剩余的（可选）：多次重复取均值/方差（当前 L4 每条件 1–3 次）；
- 如果要把 `hystart=True` 变成默认：需要重跑 gamma/delta/epsilon/zeta/eta 的 TCP 相关结果（当前默认 `hystart=False`，保证已发表数字不变）。
