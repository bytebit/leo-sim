# P3-lambda 阶段报告——P0 收尾：L4 重复（n=12 / n=7）与 15 s 亚 epoch 扫描

日期：2026-12-23　状态：已完成；直接产出 PD / PC 可用的两张图表
数据：`P3/results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/`（`l4_reps.csv` 72 行、`l4_summary.csv` 6 行含 CI、`l4_quic_reps.csv` 28 行、`l4_quic_repeats_summary.csv` 4 行）；`P2/results_beta/subepoch/epoch_sweep.{csv,json,png}`

## 1. 目标

P0 清单里成本最低、能立刻转成 PD（传输/真实协议栈）与 PC（路由扩展性）图表的两项：

1. **L4 重复**：现有 L4 回放每个条件 1–3 次，无法给区间；把 TCP（iperf3）与 aioquic QUIC 的每个条件加到 n≥7–12，报告均值 ± 95% 置信区间。
2. **15 s 亚 epoch 实验**：在已有 15/60 s 的基础上把路由周期扫成 15/30/60/120 s（S1 与 S6 完整 TLE），给出“算路成本 vs 周期”和“路径质量 vs 周期”的图。

## 2. L4 重复

### 2.1 做法

- **同一台 root 主机、同一 netns/`tc netem` 切片、同一命令**：原 `experiment.sh` 跑 r1–r3；新增 `experiment_matrix_repeats.sh` 跑 r4–r12（3 cc × 2 gap × 9 = 54 次，共 **72 次**）。`tc -s` 丢包、`ss` cwnd 轨迹、qdisc 时间线仍是原来的单次采集。
- **aioquic QUIC**：新增 `quic_repeat.sh`，r2–r7（2 cc × 2 gap × 6 = 24 次，共 **28 次**，每次 24 MiB）；quiche 仍是每条件 1 次（未重复）。
- `scripts/parse_l4_replay.py`：`_summarise` 新增 `*_ci95`（`t(0.975, n−1)·sd/√n`，n≥2）；新增 `_parse_quic_reps` / `_summarise_quic_reps`，写出 `l4_quic_reps.csv`、`l4_quic_repeats_summary.csv`。`l4_quic_summary.csv`（r1，供原有 iota 对照使用）保持不动。
- `scripts/run_p3_iota.py aggregate` 重跑：`iota_l4_vs_k3.csv` 的 L4 列更新为 n=12 均值（cubic+gap sent 33.82→**34.78**，bbr+gap 重传均值 396→**435.8**）。`P3_iota_阶段报告.md` 里的数字是 n=3 的原始结果，以本报告为准。

### 2.2 TCP 结果（n=12，均值 ± 95% CI 半宽）

| cc | gap | sent Mbps | recv Mbps | 重传率 | K3 goodput Mbps | L4 sent / K3 |
|---|---:|---:|---:|---:|---:|---:|
| reno | 0 | 56.76 ± 0.00 | 50.53 ± 0.03 | 0.000 ± 0.000 | 36.86 | 1.54× |
| reno | 0.25 | 36.69 ± 0.00 | 31.45 ± 0.10 | 0.069 ± 0.001 | 12.19 | 3.01× |
| cubic | 0 | 56.76 ± 0.00 | 49.99 ± 0.04 | 0.000 ± 0.000 | 36.05 | 1.57× |
| cubic | 0.25 | 34.78 ± 0.90 | 29.73 ± 0.42 | 0.026 ± 0.001 | 24.62 | 1.41× |
| bbr | 0 | 56.85 ± 0.00 | 49.94 ± 0.17 | 0.000 ± 0.000 | 52.29 | 1.09× |
| bbr | 0.25 | 39.65 ± 0.00 | 33.66 ± 0.26 | 0.060 ± 0.004 | 43.16 | 0.92× |

观察：

- **无中断的 sent 全部被 56.76–56.85 Mbps 的瓶颈夹住**（12 次完全相同，CI 0.00）——这是 7 跳 netem 链路的硬约束，重复性极好。
- **有中断时 reno、bbr 的 sent 也完全可重复**（CI 0.00），但 **cubic 呈双峰**：12 次里 8 次 33.82 Mbps、4 次 36.69 Mbps（发送量只差“中断窗内是否刚好重传成功”的少数段），因此 CI 为 ±0.90；这是离散的事件对齐效应而不是测量噪声。
- **recv 比 sent 更“有噪声”**：半宽在 0.03–0.42 Mbps 之间（cubic+gap 最大，0.42）。
- 与 K3 的比值在 n=12 下基本不变（BBR 0.92–1.09× 最接近；cubic/reno 无中断 1.54–1.57×，因为 K3 默认无 HyStart）；唯一随 n 变化的比值是 cubic+gap：1.41 ± 0.04×。
- PD 可用的写法：*“L4 Linux TCP，n=12；BBR 与 K3 在 0.92–1.09× 内重合，CUBIC/Reno 的 K3 缺 HyStart 造成的 1.4–3.0× 偏差显著大于重复区间。”*

### 2.3 aioquic QUIC 结果（n=7）

| cc | gap | mbps@2 s | mbps@4 s | 完成时间 s（n） |
|---|---:|---:|---:|---:|
| reno | 0 | 41.37 ± 0.61 | 47.29 ± 0.52 | 4.21 ± 0.04（6） |
| reno | 0.25 | 17.16 ± 0.08 | 23.62 ± 0.12 | —（未在 5 s 内完成） |
| cubic | 0 | 48.68 ± 0.40 | 50.18 ± 0.09 | 3.90 ± 0.02（6） |
| cubic | 0.25 | 14.49 ± 0.68 | 21.87 ± 2.39 | — |

说明：无中断完成时间有 6 个样本（1 次未在 5 s 观测窗内达到 99.5% 字节）；K3 QUIC goodput 对照为 37.0/20.6/53.9/21.3 Mbps（reno/cubic × no gap/gap），与 aioquic 的差距（cubic no-gap 0.90×，cubic gap 0.68×）大于重复区间。

### 2.4 图

`host_run_2026-12-23/l4_vs_k3_ci.png`（`scripts/l4_ci_figure.py`）：(a) TCP sent/recv 柱 + CI 与 K3 goodput 点；(b) 重传率柱 + CI 与 K3；(c) aioquic mbps@2s 柱 + CI 与 K3 QUIC。

## 3. 15 s 亚 epoch 扫描

### 3.1 做法

新增运行：S1（1,584 星 / 380 OD / 600 s，6 协议）`--routing-epoch 30` 与 `120`；S6 完整 TLE（10,532 星 / 870 OD / 120 s，`sp`、`cgr_lite`）`--routing-epoch 30` 与 `120`。与已有 15 s、60 s 合并：

```bash
cd P2
python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --routing-epoch 30  --protocols sp,load_aware,hierls,geogrid,cgr_lite,srv6 --outdir results_beta/subepoch/s1_epoch30 --quiet
python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --routing-epoch 120 --protocols sp,load_aware,hierls,geogrid,cgr_lite,srv6 --outdir results_beta/subepoch/s1_epoch120 --quiet
python3 -m leo_p2.cli compare --config configs/s6_full_tle_flow.yaml --duration 120 --routing-epoch 30  --protocols sp,cgr_lite --outdir results_beta/subepoch/s6_120_epoch30 --quiet
python3 -m leo_p2.cli compare --config configs/s6_full_tle_flow.yaml --duration 120 --routing-epoch 120 --protocols sp,cgr_lite --outdir results_beta/subepoch/s6_120_epoch120 --quiet
python3 scripts/epoch_sweep.py        # → results_beta/subepoch/epoch_sweep.{csv,json,png}
```

### 3.2 S1（600 s 窗，SP / HierLS / GeoGrid）

| epoch s | 路由次数 | SP 算路 s | SP 时延 ms | HierLS 算路 s | HierLS 时延 ms | GeoGrid 算路 s | GeoGrid 时延 ms |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 15 | 40 | 1.987 | 38.263 | 1.170 | 74.923 | 1.596 | 59.949 |
| 30 | 20 | 1.153 | 38.253 | 0.778 | 74.763 | 0.889 | 59.715 |
| 60 | 10 | 0.758 | 37.539 | 0.542 | 73.569 | 0.630 | 58.974 |
| 120 | 5 | 0.511 | 38.196 | 0.424 | 73.740 | 0.485 | 58.591 |

线性拟合 `compute_time = a + b·(路由次数)`: SP a = 0.320 s、b = 0.042 s/epoch；HierLS b = 0.021 s/epoch（约一半）；GeoGrid b≈0.039 s/epoch。时延在所有周期上极差 < 2%（SP 37.54–38.26 ms，HierLS 73.57–74.92 ms，GeoGrid 58.59–59.95 ms）。`max_util`：SP 0.443–0.469、HierLS 0.679（120 s）–0.775（15/30 s）——周期越多、看到的几何越完整，负载分布略有变化。

### 3.3 S6 完整 TLE（120 s 窗，10,532 星 / 870 OD）

| epoch s | 路由次数 | SP 算路 s | SP 时延 ms | cgr_lite 算路 s | cgr_lite 时延 ms | max_util（SP） |
|---:|---:|---:|---:|---:|---:|---:|
| 15 | 8 | 15.470 | 40.625 | 18.943 | 40.673 | 0.430 |
| 30 | 4 | 13.428 | 40.603 | 13.639 | 40.673 | 0.393 |
| 60 | 2 | 11.252 | 40.580 | 11.383 | 40.601 | 0.393 |
| 120 | 1 | 12.601 | 40.545 | 12.762 | 40.552 | 0.393 |

S6 的算路时间几乎不随周期变化（11.3–15.5 s）：固定开销（世界/图构建 + 第 1 个 epoch，约 11 s）主导，边际成本约 0.5 s/epoch（cgr_lite 约 1.0 s/epoch）；时延极差 0.2–0.3%。

### 3.4 图

`P2/results_beta/subepoch/epoch_sweep.png`：(a) 算路时间（log y）vs 路由周期（15/30/60/120 s，log x），S1 与 S6 的 SP/cgr_lite/hierls；(b) 平均时延（ms）vs 路由周期——三条曲线几乎水平。
PC 可用的写法：*“在 15–120 s 的周期范围内，路由周期只改变算路成本（S1 SP 0.51→1.99 s，线性 0.042 s/epoch；S6 11.3→15.5 s，固定开销主导），不改变路径质量（时延极差 ≤2%）；亚 epoch 的真正代价在控制面（本平台不建模）。”*

## 4. 中间产物/复现

| 路径 | 内容 |
|---|---|
| `P3/results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/raw/iperf3_*_r4..12.json` | 新增 54 个 iperf3 JSON（+ 原 18 个） |
| `.../experiment_matrix_repeats.sh`、`quic_repeat.sh` | 主机端复跑脚本 |
| `.../l4_summary.csv`（+`*_ci95`）、`l4_reps.csv`（72 行）、`l4_summary.json` | TCP 重复汇总 |
| `.../raw_quic/server_*_r2..7.json`、`l4_quic_reps.csv`、`l4_quic_repeats_summary.csv` | aioquic 重复汇总 |
| `.../l4_vs_k3_ci.png` | PD 图（`scripts/l4_ci_figure.py`） |
| `P2/results_beta/subepoch/{s1_epoch30,s1_epoch120,s6_120_epoch30,s6_120_epoch120}/` | 新增周期点 |
| `P2/results_beta/subepoch/epoch_sweep.{csv,json,png}` | PC 图与表（`P2/scripts/epoch_sweep.py`） |

## 5. 边界

- 重复只覆盖“同一主机、同一时间段”；跨时段（不同星/不同系统负载）未做；quiche 仍为 1 次/条件。
- `tc -s` 丢包、cwnd 轨迹与 qdisc 时间线没有随重复更新（仍为单次采集）。
- 15 s 扫描是 P2 路由层（每 15/30/60/120 s 重算路径），不含 K3 内逐包切换/重收敛，也不含控制面泛洪/收敛开销。
