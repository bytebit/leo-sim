# LEO-Sim · P1：轨道、真实 TLE 与终端受限拓扑内核

> 对应主方案《低轨卫星互联网大规模模拟系统方案》v1.1 的 P1 阶段（W3–W8）  
> 版本：0.1.0-p1｜日期：2026-12-21  
> 运行环境：Python 3.10+；本机验证环境为 2 核 Intel Core 5 220H / 3.8 GB 内存（结果偏保守）

P1 的目标是把模拟器的“物理底座”做对：**轨道传播 → 真实/合成星座 → 地面站与激光 ISL 几何 → 终端资源与捕获时延 → 接触区间 → 拓扑查询 API → 可视化**。本目录是可直接运行的代码、冻结数据、配置、测试与结果，不是文档草稿。

---

## 1. 快速开始

```bash
cd P1
pip install --break-system-packages -r requirements.txt   # 或使用你自己的虚拟环境
python3 -m pytest -q                                     # 16 个测试
bash scripts/run_p1.sh quick                             # 测试 + TLE 校验/分析（约 10 秒）
bash scripts/run_p1.sh full                              # 全量复现（约 1–2 分钟，视机器而定）
```

常用命令：

```bash
# 1) 校验冻结的真实 TLE 快照（SGP4 参考向量 + 批量/逐星一致性）
python3 -m leo_sim.cli tle-info --manifest data/tle/starlink_20261221/manifest.json

# 2) 真实 TLE 分析（CSV + 图）
python3 -m leo_sim.cli tle-analyze --config configs/s6_tle_starlink.yaml --outdir results/tle_analysis

# 3) 拓扑快照（t 为相对 epoch 的秒数）
python3 -m leo_sim.cli snapshot --config configs/s6_tle_starlink.yaml --t 0 --write-csv \
  --out-prefix results/snapshots/s6_tle_t0

# 4) 接触区间（ISL + 地面站）
python3 -m leo_sim.cli contacts --config configs/s6_tle_starlink.yaml --duration 600 --step 10 --ground \
  --out-prefix results/contacts/s6_10min

# 5) 100k 压力基准（快照 + 10 分钟/1 小时接触区间）
python3 -m leo_sim.cli benchmark --config configs/s5_100k_stress.yaml --repeats 5 \
  --out results/benchmark_s5_100k.json

# 6) 可视化（PNG + HTML 看板）
python3 -m leo_sim.cli visualize --config configs/s6_tle_starlink.yaml --t 0 --outdir results/viz_s6

# 7) HTTP 查询 API
python3 -m leo_sim.cli serve --config configs/s6_tle_starlink.yaml --port 8080
#   GET /health
#   GET /meta
#   GET /topology?t=0&ground=1&edges=1&limit=100
#   GET /contacts?duration=600&step=10&ground=0&rows=20
```

**看板入口**：`results/viz/index.html`（聚合图）；单场景看板：`results/viz_s6/index.html`、`results/viz_s1/index.html`。  
**阶段报告**：`docs/P1_阶段报告.md`。

---

## 2. 目录结构

```text
P1/
├── README.md
├── requirements.txt
├── pyproject.toml
├── leo_sim/
│   ├── timeutil.py      # UTC/JD、GMST、ECI↔ECEF
│   ├── geometry.py      # WGS-84、仰角/斜距、线段净空、ISL 角速率、速率档位
│   ├── link_budget.py   # 参数化链路预算（FSPL/孔径增益/噪声/Shannon/硬件上限 → 距离-速率）
│   ├── orbit.py         # Walker Delta/Star 生成 + J2 长期项传播
│   ├── tle.py           # 真实 TLE 解析/过滤/快照；SGP4（Vallado sgp4 库）；参考向量校验
│   ├── edges.py         # 4/3 终端 Walker 环形网格；真实 TLE 的 k-NN 几何网格与终端预算
│   ├── topology.py      # 拓扑快照、ISL/地面站接触区间、捕获时延、地面站天线选择
│   ├── config.py        # 场景 YAML → 世界（目录/边集/地面站/引擎）
│   ├── api.py           # 标准库 HTTP 查询 API
│   ├── viz.py           # matplotlib 可视化 + 静态 HTML 看板
│   └── cli.py           # 命令行入口
├── configs/
│   ├── s0_smoke.yaml            # 100 星 / 5 站（真实城市）
│   ├── s1_starlink1.yaml        # 1,584 星（72×22，550 km / 53°）/ 50 站
│   ├── s4_50k.yaml              # 50,000 星 / 20 壳层 / 300 站（v1 流级硬目标场景）
│   ├── s5_100k_stress.yaml      # 100,000 星 / 20 壳层 / 500 站（压力包络）
│   └── s6_tle_starlink.yaml     # 真实 TLE 快照 / 50 站
├── data/tle/starlink_20261221/
│   ├── starlink.tle             # 5,952 条真实 TLE（CelesTrak，2026-12-18～21 epoch）
│   └── manifest.json            # 来源、抓取时间、哈希、条数、截断说明
├── tests/                       # pytest：轨道、几何、Walker 边、TLE、拓扑、链路预算
├── scripts/
│   ├── run_p1.sh                # 一键复现
│   └── make_p1_assets.py        # 聚合图与看板
├── results/                     # 快照/接触区间/基准/TLE 分析/图
└── docs/
    └── P1_阶段报告.md
```

---

## 3. 场景与数据

| 场景 | 星数 | 构型 | 地面站 | 说明 |
|---|---:|---|---:|---|
| `S0_smoke` | 100 | 1 壳层，550 km / 53°，10×10 | 5（北京/伦敦/纽约/悉尼/圣保罗） | 单元测试与最小示例 |
| `S1_starlink1` | 1,584 | 1 壳层，550 km / 53°，72×22 | 50（Fibonacci 均匀） | Walker 基准；90 分钟接触区间演示 |
| `S4_50k` | 50,000 | 20 壳层 × (25 面 × 100 星)，500–1,200 km | 300 | 流级硬目标场景（P2 使用；P1 做基准） |
| `S5_100k_stress` | 100,000 | 20 壳层 × (50 面 × 100 星)，500–1,200 km | 500 | 压力包络；P1 测拓扑/接触区间上限 |
| `S6_tle_starlink` | 5,952 | 真实 TLE 快照，SGP4 | 50 | 首版真实数据基线 |

### 真实 TLE 快照说明

- 来源：CelesTrak `GROUP=starlink&FORMAT=tle`；抓取时间 2026-12-21 07:07 UTC。
- 抓取工具在 1,000,000 字节处截断，快照保留**完整记录前缀 5,952 条**（校验和通过、按 NORAD ID 去重）。这是“真实 TLE 子集”，不是完整目录；manifest 中已完整披露，后续可替换为完整/授权数据。
- TLE epoch 范围：2026-12-18 21:57:54 UTC ～ 2026-12-21 04:21:22 UTC；场景 epoch 2026-12-21 06:00:00 UTC 时 TLE 年龄为 0.07–2.33 天（中位数 0.66 天）。
- 快照 SHA-256 记录在 `manifest.json`；实验期间不访问外网。

### 传播与坐标（P1 约定）

- 合成 Walker：圆轨道 + J2 长期项（RAAN、纬度幅角速率），ECI(近似 J2000) → GMST → ECEF。
- 真实 TLE：Vallado `sgp4` 库在 TEME 系传播，经 GMST 旋转到 ECEF/PEF；忽略极移与章动（P1 近似，文档化）。
- 地面站：WGS-84 大地坐标 → ECEF；仰角用站心“上”向量计算；10° 门限、4 副天线、20 Gbps/馈电链路默认。
- ISL 可用判据：`距离 ≤ max_range_km`、`线段-地心最短距离 > R_E + 100 km`、`视线角速率 ≤ max_tracking_rate_deg_s`。
- 接触区间：几何可用区间扣除 `acquisition_s = 5 s`；地面站按“每步最高仰角选 4 颗星”生成接触区间，不建模雨衰/日凌（P2 扩展）。

### 参数化链路预算（`leo_sim/link_budget.py`，2026-12-23）

此前 ISL 速率来自 `rate_for_range` 的两档实测档位（200 Gbps @ ≤1,000 km、100 Gbps @ ≤5,400 km）。`LinkBudget` 提供一个**可配置的物理公式链路**，把“速率”换成“距离-速率曲线”：

- 输入：波长 1550 nm、发射功率 0.5 W、收发孔径 0.10 m、孔径效率 0.5、带宽 12.5 GHz、噪声系数 5 dB、实现余量 3 dB、硬件上限 200 Gbps（`isl.link_budget` 可逐项覆盖）。
- 计算：`G = (πD/λ)²·η`（dB）、`FSPL = (4πd/λ)²`、`N = k·T·B·NF`、`SNR = P_tx·G_tx·G_rx / (L_FSPL·N)`，`C = min(hardware_cap, B·log2(1 + SNR/margin))`；`max_range_km(rate)` 反解。
- 默认参数曲线：500 km → 191.4 Gbps、1,000 km → 166.4、2,000 km → 141.4、3,000 km → 126.8、4,000 km → 116.4、5,400 km → 105.6、6,000 km → 101.8、8,000 km → 91.5 Gbps；`max_range(100 Gbps) = 6,313 km`。
- 启用：场景 YAML 的 `isl.rate_model: link_budget`（默认 `profile` 保持不变，已有结果数字不受影响）；`topology.py` 的四处取速率全部走 `_rates(range_km)`。
- 测试：`tests/test_link_budget.py`（单调/上限、FSPL −20log10(d₂/d₁) 规律、`max_range` 自洽、孔径减半 2×6.02 dB 与 100 Gbps 射程 <0.7×、`rate_model: link_budget` 切换 s0_smoke 曲线）。
- 说明：默认参数下 1,000 km 处 166 Gbps 低于 profile 的 200 Gbps 档、5,400 km 处 105.6 略高于 100 Gbps 档，而 5,400 km 以外 profile 为 0 但预算仍有 91.5 Gbps（8,000 km）；两者差异属“理想光学链路 vs 工程档位”，可并存做敏感性对比；激光链路雨衰/云衰、指向抖动、日凌未建模。

### 终端受限拓扑

- **Walker 4 终端**：同面环（±1）+ 面间环（相邻面同槽位，每个卫星自然获得左右 2 个面间邻居）→ 每星 4 条边，无向边数 = `2 × 卫星数`。
- **Walker 3 终端**：同面改为“去掉 0→1 边的链”，槽位 0 作为跨面枢纽（2 条面间环边，占终端 1/2），其余槽位增加配对式面间边（终端 2），全图连通且每星 ≤3 个终端。`tests/test_walker_edges.py` 验证连通性与终端预算。
- **真实 TLE**：在 0/300/600 s 三个采样时刻取每星 k=8 最近邻并集，经距离/净空/角速率过滤，再按平均距离贪心选择、每星终端预算 ≤4；终端索引显式记录。**当前是静态分配，动态重分配留待 P2**。

> 多壳层（S4/S5）在 P1 中**不做跨壳层 ISL**；各壳层通过地面站桥接。跨壳层中继策略（`designated_relay`）在方案中保留，P2 再实现。

---

## 4. P1 验收对照

| P1 计划项 | 状态 | 证据 |
|---|---|---|
| Kepler+J2 Walker 传播 + 多壳层生成 | 完成 | `leo_sim/orbit.py`；`tests/test_orbit_geometry.py`；100k 生成 0.08 s |
| 真实 TLE 管道（冻结/过滤/SGP4/TEME→ITRF/校验） | 完成 | `leo_sim/tle.py`、`data/tle/starlink_20261221/`、`results/tle_analysis/`、`results/tle_info.json` |
| SGP4 参考向量校验 | 通过 | NORAD 00005 13 个时刻，最大位置误差 4.73e-9 km；批量 vs 逐星最大差 1.44e-4 km |
| 地面站几何/可见性 | 完成 | `geometry.py` + `topology.py`；S6 50 站可见星均值 79.3、最大 140 |
| ISL 距离/净空/角速率/速率档位 | 完成 | `geometry.isl_observables`、`rate_for_range`；单元测试 |
| 终端资源生命周期 | 部分完成（P1 范围） | 4/3 终端 Walker 拓扑、TLE 终端预算、`acquisition_s` 扣除；完整状态机（先建后断/重捕/日食功率）留 P2 |
| 接触区间生成 | 完成 | S6 10 分钟 ISL 12,187 条/地面 1,883 条；S5 100k 10 分钟 200,000 条，4.5 s |
| 拓扑查询 API | 完成 | `api.py` `/health` `/meta` `/topology` `/contacts`；已本机联调 |
| 可视化 v0 | 完成 | `results/viz/index.html`、`results/viz_s6/`、`results/viz_s1/` |
| 100k 单快照 ≥1/s | 通过（远超） | 均值 0.100 s → 约 10 次/秒（2 核 VM，无地面站边） |
| 100k 接触区间 1 小时 ≤10 分钟 | 通过（远超） | 1 小时 / 30 s 步长：7.1 s；10 分钟 / 10 s 步长：5.3 s |
| 单元测试/回归 | 通过 | `16 passed`（含 4 项 `test_link_budget.py`） |

---

## 5. P1 关键结果（本机实测）

- **S6 真实 TLE 拓扑（t=0）**：候选 11,656 条，激活 11,243 条（96.5%）；平均度 3.778、最大 4、15 颗零度星；链路距离 p50 413 km、p95 1,161 km；传播时延 p50 1.38 ms、p95 3.87 ms；激活容量约 2,243 Tbps。
- **S6 10 分钟接触区间**：ISL 12,187 条，其中 11,226 条在窗口结束时仍活跃（右删失，多集中在 595 s = 窗口 600 s − 5 s 捕获）；961 条在窗口内结束（均值 289.7 s、中位 285 s），531 条边出现多段接触；地面站 1,883 条、均值 63.7 s、每站 37.7 次切换（含窗口截断）。
- **S1 Walker 90 分钟**：ISL 3,168 条接触全部持续 5,395 s（599 s 几何有效扣 5 s 捕获），在 1°/s 跟踪门限下未出现面间链路关闭；地面站 7,846 条、均值 129 s、每站 157 次切换；50 站中有 2 个高纬站全程不可见。
- **100k 基准**：快照 0.100 s/次（10.0 次/秒），10 分钟/10 s 接触 5.3 s，1 小时/30 s 接触 7.1 s，峰值 RSS 456 MB（本机 2 核 / 3.8 GB）。
- **50k 基准**：快照 0.045 s/次（22.2 次/秒），1 小时/30 s 接触 3.1 s，峰值 RSS 276 MB。

> 注意：以上在 2 核 / 3.8 GB 的轻量环境中测得，明显弱于目标 64 核 / 256 GB，属于保守结果；100k 场景只证明 P1 拓扑/接触区间层可行，不代表流级或端到端 100k 验收。

---

## 6. 已知边界与 P2 交接

1. **TLE 快照不完整**：工具 1 MB 截断导致 5,952 条前缀；P2/PB 论文可换用完整快照并重跑同一管道（接口不变）。
2. **TLE 邻居是静态分配**：候选集仅取 0/300/600 s 的 k-NN 并集，未模拟在轨动态重指向；长窗口（>10 分钟）结果应视为下界/趋势。
3. **离散时间步**：接触起止时刻精度等于 `step_s`（S6/S1 为 10–30 s）；后续可用解析求根/二分细化 AOS/LOS。
4. **链路生命周期**：P1 只扣 `acquisition_s`；先建后断、重捕超时、日食功率、太阳规避、终端切换失败率在 P2 实现。
5. **跟踪门限较宽松**：1°/s 下 Walker 环网在 90 分钟/6 小时内无面间掉链；P2 需结合文献/实测标定更真实的角速率门限，并做 3 vs 4 终端敏感性。
6. **无路由/传输层**：本阶段不做网络层/传输层；`edges` 与 `contacts` 即 P2 流级引擎的输入。
7. **地面站模型简化**：无雨衰/日凌/仰角-速率曲线；高纬站对 53° 壳层不可见是合理结果（S1 50 站中 2 站），P2 应做站址选择与多壳层补盲。
8. **跨壳层**：S4/S5 壳层间当前只通过地面站桥接，无跨壳层 ISL；P2 可加 `designated_relay`。
9. **输出格式**：P1 用 CSV/JSON（环境未装 pyarrow）；Parquet 支持在 P2 加装 `pyarrow` 后启用，不改变接口。

**P2 直接复用**：`World`/`TopologyEngine.isl_state`/`contact_intervals`；`TopologySnapshot` 的边表、速率、时延与终端号；`S4_50k` 与 `S5_100k` 配置；`S6` 真实 TLE 快照与校验结果。

---

## 7. 结果文件索引

- `results/tle_info.json`、`results/tle_analysis/tle_summary.json`、`results/tle_analysis/tle_records.csv`
- `results/snapshots/s6_tle_t0.{summary.json,sats.csv,isl_active.csv,ground_links.csv}`
- `results/snapshots/s1_t0.*`
- `results/contacts/s6_10min.*`、`s1_90min.*`、`s5_100k_10min.*`
- `results/benchmark_s1.json`、`benchmark_s4_50k.json`、`benchmark_s5_100k.json`
- `results/viz/index.html`（聚合看板）、`results/viz_s6/index.html`、`results/viz_s1/index.html`
- `docs/P1_阶段报告.md`（数据、基准、偏差与结论）
