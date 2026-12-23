# LEO 仿真系统的设计目标与用户需求：文献与网络调研

日期：2026-12-22　方法：论文检索（IMC / NSDI / ATC / WWW / TMA / IFIP Networking / IEEE ICNP / 综述）+ 标准与项目文档（IETF、3GPP、CCSDS、GitHub、项目页）
关联：本调研用于复核 `低轨卫星互联网模拟系统方案.md` 的设计目标，并对照当前 LEO-Sim（P1 轨道/拓扑 · P2 流级路由 · K3 切片与传输）找差距。

---

## 0. 摘要

1. **领域已经从"算路 + 时延"走到"真实协议栈 + 基准化 + 实测校准"。** 2020–2022 的代表工具是 ns-3 上的分组级模拟器 Hypatia 和分析/流级的设计工具 StarPerf；2023 起出现容器/虚拟机仿真器（StarryNet、Celestial、OpenSN、xeoverse、RHONE），强调跑真实 Linux 协议栈与用户代码；2024–2026 的评测与综述指出**这些仿真器与真实 Starlink 测量仍有明显差距**（地星连接模型过简、缺少终端调度/大气/热/能量），且没有单一平台同时做到"高保真、低开销、可扩展"。
2. **"保真度—规模—成本"三角是核心设计约束。** 文献反复在三点之间取舍：分析/流级模型可到 83k 卫星、几分钟完成设计探索（LEOCraft、StarPerf），但看不到协议细节；ns-3 分组级可看 TCP/UDP 行为（Hypatia），但预处理与运行以小时计；真实栈仿真（StarryNet、xeoverse、RHONE）最真实，但单机只能到数百至上千卫星，且更新时延大、资源开销高。
3. **传输层是 2024–2025 的焦点。** Starlink 实测揭示了约 15 s 的网络重配置周期与切换引发的突发丢包（StarQUIC 报告 12/27/42/57 s 的切换时刻，基于切换感知的 cwnd freeze 可把 QUIC 完成时间改善最多 35%）；IETF BMWG 的 ISTN 传输基准草案（2024-10）要求在隔离环境中复现 LEO 动态性、按实测动态设置丢包与时延、沿用 RFC 6349 并扩展到 QUIC，并报告 tail RTT（p90/95/99）、传输效率与逐秒缓冲时延占比。
4. **对仿真器的新需求：数据口径与方法学。** 我们自己的 PB 工作表明：TLE 目录是否完整、左/右删失的处理、时间窗与候选池口径，能**反转"真实星座 vs Walker 对照"的结论方向**（前缀 5,952 颗 vs 完整 10,532 颗）。因此"可复现的真实数据快照 + 匹配对照 + 统计口径披露"应被视为仿真器的设计目标之一，而不仅是论文规范。
5. **对当前 LEO-Sim 的定位判断。** 我们在"真实 TLE + 终端受限几何 + 跨尺度（流体 K2 → 切片分组 K3）+ 可核对的解析守恒 + 方法学审计 + 轻量可复现（零依赖核心、31 项测试、Web 界面与手册）"上有差异化优势；最大缺口依次是：**L4 真实协议栈回放与 ISTN 基准指标**、**链路预算/PHY 与 Doppler/天气**、**CGR/时间扩展图与接触计划路由**、**测量校准与统计区间**、**实时/系统级（能量、热、在轨计算）与 5G NTN 对齐**。

---

## 1. 调研问题与材料

**问题**：(a) LEO 网络仿真系统面向哪些用户、各自要回答什么问题？(b) 文献与标准对"设计目标"的共识与分歧是什么？(c) 这些目标如何折算成可验收的工程需求，我们做到哪一步？

**材料三类**：

| 类别 | 代表 | 用途 |
|---|---|---|
| 仿真/仿真器平台论文与综述 | Hypatia (IMC'20)、StarPerf (ICNP'20)、StarryNet (NSDI'23)、xeoverse (IFIP Networking'24)、RHONE 与 LEOCraft (USENIX ATC'25)、ns-3 框架综述 (SPE 2025)、星座仿真器实验评测 (arXiv 2026) | 设计空间、能力矩阵、已知失效模式 |
| 测量与基准方法 | Starlink 多面观测 (WWW'24)、WetLinks (TMA'24)、StarQUIC (LEO-NET'24)、Richter 等纵向测量 (IETF-123 MAPRG)、IETF BMWG ISTN 传输基准草案 (2024-10) | 要复现的真实现象与指标定义 |
| 标准与体系 | 3GPP TR 38.811/38.821（NTN 信道/方案）、CCSDS 734.3-B-1 SABR（即标准化 CGR）、BPv7 (RFC 9171)、LTP (CCSDS 734.1-B-1)、ION/HDTN | 系统级与 DTN 需求、互操作接口 |

> 说明：2026 年的几条来源（模拟器评测预印本、数字孪生综述、路由综述）是 arXiv/期刊最新在线版本，结论以原文为准；下文的数字均标注出处编号（见 §10）。

---

## 2. 用户画像：谁在用 LEO 仿真器，要回答什么

| 用户 | 典型问题 | 关心的指标/产物 | 对仿真器的硬要求 |
|---|---|---|---|
| **网络协议研究者（高校/实验室）** | 新路由/拥塞控制/切换感知传输/DTN 在 LEO 上是否更好？为什么？ | 吞吐、尾时延、丢包/重传、公平性、收敛时间、状态轨迹 | 真实协议栈或忠实抽象、可插拔、确定性可复现、能导出 trace 与因果解释 |
| **星座/系统架构师** | 轨道高度/倾角/壳层数/kNN 度/GS 数量与位置/ISL 容量如何取舍？成本与容量如何权衡？ | 覆盖、时延分位、区域吞吐、容量、链路利用率、设计空间帕累托 | 大规模（万级星）、多壳层、快速参数扫描、设计优化与可视化（LEOCraft、StarPerf 的定位） |
| **运营商/网络规划者** | 现有星座在真实流量/故障/天气下的 QoS 与容量瓶颈在哪里？ | 区域 KPI、切换影响、SLA 违规概率、故障影响范围 | 真实星座数据（TLE/地面站位置）、动态业务矩阵、失效/中断、可校准到实测 |
| **协议/芯片/设备厂商** | 在轨/终端侧 TCP/QUIC/PEP/DTN 栈、在轨计算与存储预算是否可行？ | 真实内核吞吐、CPU/内存/能量/热、软件在环 | 跑真实二进制与内核（仿真器/容器/HIL）、硬件资源建模（RHONE）、可交互调试 |
| **标准与测试机构（IETF/3GPP/CCSDS）** | 如何公平比较两个传输实现？NTN 的 TA/Doppler/HARQ 假设是否被正确模拟？ | 可重复的基准方法、术语、指标定义、参考场景 | 基准流程与指标标准化（IETF ISTN 草案）、与 3GPP 参考参数对齐（600/1200 km、25.76 ms、24 ppm 等） |
| **应用/内容方（CDN、云游戏、直连终端、遥感）** | 端到端应用体验如何？在轨处理/边缘卸载是否有价值？ | 应用层时延/吞吐、能耗、在轨处理时延 | 应用模型、在轨计算模型、端到端路径（含地面段） |

**要点**：用户不是只有"网络研究者"。设计类用户要的是"快 + 大 + 可优化"，验证类用户要的是"真 + 可校准 + 可复现"，系统类用户要的是"能量/热/计算/标准对齐"。一套平台很难全占，必须明确优先级与边界——这正是 Hypatia（协议）、LEOCraft（设计）、StarryNet/RHONE（真实系统）各自分工的原因。

---

## 3. 文献与标准中反复出现的设计目标

### 3.1 规模与保真度的三角

- **Hypatia**（IMC 2020）：`satgenpy`（Python 预计算星座与逐时隙路由/转发）+ `ns3-sat-sim`（ns-3 分组级，TCP/UDP 应用）+ `satviz`（Cesium 三维可视化）。其思路是"用预计算换规模"：把轨道/拓扑/路由算好，ns-3 只做分组级传播。后续综述指出其预处理代价巨大（Starlink 200 s、100 ms 快照的路由表计算可超过 450 分钟），链路容量是固定值而非 RF/SNR 推导，可见性模型简化（忽略地球曲率），因此更适合"端点相关/高层协议"的评估，而不适合底层物理保真 [1][8]。
- **ns-3-leo**：不预计算，全部在 ns-3 内实现（轨道、可见性、AODV 动态路由），灵活性高但更慢、时延方差更大；综述结论：**没有哪个 ns-3 框架覆盖全部需求，验证与可复现仍是空白** [8]。
- **StarryNet**（NSDI 2023）：把"数字孪生"落到容器仿真——Constellation Observer/Synchronizer/Orchestrator，每颗星/地面站/终端一个容器，**运行真实用户代码与网络功能**，可多机扩展；目标是星座一致性、系统真实性与灵活性 [2]。但它本质是"仿真器 + 容器"，规模受限（2026 年的评测在 1,584 星场景上无法完成）[7]，且不追求实时。
- **xeoverse**（IFIP Networking 2024）：Mininet 轻量虚拟机；通过三条策略实现**实时仿真（1 仿真秒 = 1 墙钟秒）**：预计算拓扑与路由变化、仅更新发生变化的 ISL、只关注与场景相关的 ISL；论文报告总仿真时间比 Hypatia 快 2.9×、比 StarryNet 快 40× [4]。
- **RHONE**（USENIX ATC 2025）：面向上百颗 COTS 卫星的**空间计算网络**仿真；离线阶段用 80 万+ 条真实卫星遥测与芯片在环镜像建立功耗、热、轨道、网络与计算模型；在线阶段用 Docker + "卫星 COTS 对齐器/网络对齐器"复现资源约束与节点失效；单节点支持约 700 颗星，功耗/计算模型误差 < 5%、热模型误差 1.3–2.5 °C [6]。
- **LEOCraft**（USENIX ATC 2025）：流级设计探索——给定 6 个壳层参数自动生成 TLE，Yen K 短路 + 线性规划多商品流求吞吐；Starlink Gen1 三壳层 3,888 星约 2.5 分钟（Hypatia 单壳层 RTT 都要数小时）；用进程级并行绕开 GIL，并做设计空间剪枝与优化；评测可到 83k 星、1k 地面站 [5]。
- **StarPerf**（ICNP 2020）：区域到区域的性能画像 + "星座缩放"以探索未部署星座；2.0 版改为纯 Python 并增加 Cesium 可视化、安全仿真（链路泛洪、能量耗尽攻击）与流量/能耗插件 [3]。
- **星座仿真器实验评测**（arXiv 2026）：StarryNet / OpenSN / Celestial 三者都与 WetLinks 的实测**对不上**——主因是地星连接模型过简，缺少终端调度与大气；在轨更新时延"大、无界且常常打断实验"；OpenSN 资源占用最高，Celestial（Firecracker 微虚机 + eBPF）资源最低但保真度更低且不跑路由协议 [7]。
- **数字孪生综述**（JEIT/arXiv 2026）：STARRYNET、SERENADE 等平台的对比结论是——**尚无平台同时达到高保真、低开销、可扩展**；多数"数字孪生"只是"准孪生"（不持续使用实时遥测）[9]。

**归纳**：领域公认的设计目标是"在给定硬件预算下最大化可解释的保真度"，具体是三选二式的：
(1) 大尺度（10⁴–10⁵ 星，设计/覆盖/容量问题）；(2) 分组/协议级真实（队列、TCP/QUIC、切换、DTN）；(3) 真实栈/真实系统（Linux 内核、在轨计算、功耗热）。
**没有平台能同时拿满三项**——这就是为什么需要多保真度分层、可对齐的跨尺度方法（我们的 K2→K3 正是这个思路）。

### 3.2 LEO 特有的物理与几何

- 轨道/星座：TLE/SGP4 与 Kepler+J2（Walker 合成）两类来源都要支持（Hypatia 的 satgenpy、LEOCraft 的 TLE 生成、StarryNet 的开放星座数据）[1][2][5]。
- 链路几何与终端约束：ISL 最大距离、地球遮挡/大气余量、跟踪角速度与**捕获/释放时延**、每星终端数（kNN 候选 + 选边）、GSL 仰角门限与天线分配。Hypatia 的"固定容量/简化可见性"被综述点名 [8]；2026 评测把"地星连接模型过简"列为首要保真度缺陷 [7]。
- **链路预算/物理层**：容量应由距离、频段、天线、天气（ITU 衰减）推出，而不是固定 Gbps；3GPP TR 38.811 给出了 NTN 信道与 Doppler 模型，TR 38.821 给出 LEO 参考参数（透明转发最大往返 25.76 ms、最大 Doppler 24 ppm、变化率 0.27 ppm/s、多普勒+时延预补偿、公共 TA + UE 差分 TA、HARQ/RA 增强、条件切换）[15]。这些都是"以 5G NTN 为目标"的仿真器必须对齐的输入。
- **切换与重配置**：Starlink 实测显示约 15 s 的全球重配置周期（吞吐/时延在边界抖动）与 12/27/42/57 s 的切换时刻；切换引发突发丢包（WetLinks：25% 以上的测量含丢包，丢包多以单包/短突发出现并集中在切换；移动场景丢包率与突发长度远高于静止）[10][11][12][13]。→ 仿真器需要"周期性切换/重配置 + 突发丢包"的原生事件，而不是只在拓扑里换一条边。

### 3.3 网络层：路由、失效、接触计划

- 路由谱系：集中式快照最短路 / 负载感知 / 分层（HierLS 类）/ 地理路由 / 源路由（SRv6）/ 时间扩展图（TEG）/ 接触图路由（CGR）/ 分布式协议；分歧集中在集中 vs 分布、按跳 vs 按到期时间、对预测误差的鲁棒性、路由震荡与收敛开销 [17][18]。
- **TEG 与 CGR 的规模问题**：TEG 的图规模随"卫星数 × 时间片"膨胀，星上实时不可行；CGR 的候选路径随星座规模膨胀，需要区域化/图压缩/分段；CGR 已标准化为 CCSDS SABR（734.3-B-1，2019），被 NASA ION 与 HDTN 实现并在 ISS 等任务中使用，路由输入是**接触计划**（含收发端、起止时间、数据率）[16]。
- **失效与中断**：需要边故障、整星故障、接触中断（可来自真实接触表）、区域性中断/天气；以及故障下的重路由/重收敛统计。社区目前普遍通过"连接事件 + 路由重算"表达，但对"失效对传输层的次生影响（RTO/PTO 退避、cwnd 塌缩）"的刻画在多数平台中缺位——这正是我们把 K3 做成"切片 + 传输抽象"的着力点 [4][7][8]。
- **共享地面段容量**：多颗星与多个 GS 共享馈电/关口站容量是现实（Starlink 的 PoP/地面站距离效应在实测中显著），但多数仿真器把 GSL 当作独立管道 → 我们在 P2-beta 的"每 GS 每方向共享容量"修正是对的方向 [10][12]。

### 3.4 传输层与基准化（2024–2026 的新重点）

- **真实栈 vs 抽象**：Hypatia/ns-3-leo 用 ns-3 的 TCP/UDP 模型（近似真实）；StarryNet/xeoverse/RHONE 跑真实 Linux 内核协议栈（但规模小）；我们的 K3 用 TCP-SACK/QUIC/MPQUIC/DTN 的**切片级抽象**（规模与可解释性好，但非真实内核）。IETF 方法学把"可重复、可比较"放在首位，并不指定必须用哪种实现 [14]。
- **IETF BMWG ISTN 传输基准草案（draft-lai-bmwg-istn-transport-01，2024-10）** 的要求可直接当作传输层验收清单 [14]：
  - 测试环境须是隔离的基准环境，**动态复现** LEO 特性（拓扑/时延变化、动态丢包、链路质量下降、频繁切换、链路中断与资源波动）；
  - 空间段时延可按"两个激活 ISL 各一半"设置，并随卫星路径动态更新；**丢包率 SHOULD 按真实测量动态设置**（目前没有 GSL 丢包模型）；
  - 沿用 RFC 6349 并扩展到 QUIC；吞吐测试 SHOULD > 180 s，按终端类型报告；
  - 报告 RTT 的均值/四分位，推荐 **p90/p95/p99**（尾时延是 ISTN 的 KPI）；**传输效率**（未重传字节占比）；**缓冲时延占比**（测试中 RTT 相对基线的增幅，建议逐秒计算基线并取平均）。
- **切换感知传输**：StarQUIC 在 Mininet 与真实 Starlink 上验证"检测到预定切换时刻就冻结 cwnd"，QUIC 完成时间最多改善 35%，对 CUBIC/BBR 均有效；并指出 BBRv2 在真实 Starlink 上因更敏感于丢包而显著差于 BBRv1 [12]。
- **测量提示的传输问题**：Starlink 空闲 RTT 约 40 ms（陆地蜂窝约 46 ms、光纤约 9 ms），下载吞吐中位约 200–250 Mbps、峰值 > 400 Mbps；传输中 RTT 可膨胀 2–4×（bufferbloat），且存在 15 s 周期的边界抖动 [10][11][13]。→ 仿真器需要"时变容量 + 队列膨胀 + 边界事件"的传输实验，而不是恒定瓶颈。

### 3.5 系统级与空间环境

- 在轨计算、功耗、热：RHONE 用遥测驱动的功耗/热模型把"仿真"推进到"系统级"（700 星单机、误差 < 5% / 1.3–2.5 °C）[6]；StarPerf 2.0 把安全（泛洪/能耗攻击）纳入模拟 [3]。这代表一类用户需求：**协议/算法不是孤立的，星上 CPU/内存/能量/温度会改变结果**。
- 3GPP NTN：透明 vs 再生载荷、Earth-fixed vs moving beam、时延/多普勒预补偿、TA、HARQ 与条件切换 [15]。如果仿真器想被 5G/6G NTN 研究者采用，至少要能与 TR 38.821 的参考场景参数对齐（600/1200 km、25.76 ms、24 ppm、0.27 ppm/s、>10° UE 仰角）。
- DTN：BPv7（RFC 9171）去掉了 BPv6 的保管转移与优先级；CCSDS SABR（CGR 标准）依赖接触计划；BPv7/LTP 的实现在 ION/HDTN 中已用于 ISS 等任务 [16]。对 LEO 来说，DTN 的定位是"接触中断/高时延/容断场景的补充"（与 2024–2025 的 "DTN for direct-to-satellite IoT / CGR for mega-constellation" 研究一致），而不是 TCP/QUIC 主线的替代。
- 数字孪生：从"离线评估"走向"遥测同步 + 闭环调度"（DTSN 构想在大型 LEO 星座上做跨域联合仿真，覆盖运动学漂移、部件失效与对抗干扰；JEIT 综述指出当前缺口是高动态虚实同步与跨层联合优化）[9]。这属于长期方向，而非当前研究者的刚需。

### 3.6 可信度、可复现与数据口径

- 2026 年的模拟器评测以 WetLinks 实测为基准，结论是"没有仿真器能对上真实测量"；ns-3 框架综述也把"验证与可复现"列为空白 [7][8]。可复现研究（SIGCOMM 2026 对移动 Starlink 测量的重复性研究）进一步提示：**测量/仿真结论对方法学高度敏感**，需要公开脚本、数据与基线。
- 我们自己的 PB 工作给出了一个仿真器设计者容易忽视的维度：**数据口径本身会改变结论**。[19]
  - 真实 TLE 目录用前缀 5,952 还是完整 10,532 条，会**反转**"真实星座 vs Walker 对照"的结论方向（p95、new contacts 等）；
  - 左删失/右删失、接触窗口、候选池与"可见即连"vs"可用才连"的选择器（unaware 9,570 active vs availability-aware 20,711 active）会显著改变拓扑统计；
  - 必须披露快照（文件哈希）、筛选条件（SATCAT 状态、去衰减）、时间窗/相位集、匹配对照。
- 因此"可复现数据快照 + 匹配对照 + 删失标注 + 多相位/多 epoch 采样"应当成为 LEO 仿真器的设计目标与验收项，而不只是论文附录。

### 3.7 可用性与工程

IETF 方法学草案对评估方法提出的要求是：**真实性、灵活性、低成本与易用性、跨域数据集支持** [14]。工具层面的共识是：配置驱动 + 脚本化可复现（Hypatia、StarPerf、LEOCraft 都开源并提供复现脚本）；可视化（Hypatia 的 Cesium、StarPerf 2 的 Cesium、LEOCraft 的可视化模块）；容器化/隔离（StarryNet、xeoverse、RHONE、OpenSN、Celestial）；与现代工作流对接（Python API、JSON/YAML、结果可机读）。

---

## 4. 设计目标：12 条可验收的 G 目标（综合文献后给出）

| 编号 | 设计目标 | 文献/标准依据 | 建议验收标准（可量化） |
|---|---|---|---|
| **G1** | **真实、可追溯的星座与轨道输入**：TLE 快照冻结 + SGP4/J2，合成 Walker 可对照；目录/筛选/时间口径固定并披露 | [1][2][5]；PB [19] | 同一快照哈希重跑逐位一致；不同目录（前缀/完整）差别在报告中显式说明；SGP4 误差与参考向量可比 |
| **G2** | **终端受限的几何与链路可达性**：ISL 距离/遮挡/角速度/捕获时延/终端数；GSL 仰角/天线分配；可扩展链路预算与天气 | [1][8][15] | 接触区间带删失标注；中断/恢复可追踪；给定仿真时间覆盖率与独立几何计算一致 |
| **G3** | **动态拓扑与接触计划**：接触/断链/切换/周期性重配置作为一等事件，输出标准化 contact plan（可被 CGR/TEG 消费） | [16][12][11] | 从 P1 接触表生成 outages/contact plan 并驱动 K3（本仓库已做）；支持真实 15 s 级切换模型（待补） |
| **G4** | **多保真度、可对齐**：分析/流级/分组切片在同一场景与时间轴上可切换，关键指标在层间可核对 | [5][1] | 流级与切片分组的容量/时延/丢包在简化情形下误差 <1–3%（我们 alpha 已验证到逐字节）；BDP/分支处理有界 |
| **G5** | **协议生态开放**：路由与传输均可插拔；传输至少提供"忠实抽象"与"真实栈回放"两条路径；含 DTN 补充 | [14][16][2][4] | 新协议接入只改插件+配置；运行 Linux 内核 TCP/QUIC 的 L4 回放（待补）；DTN 存储-转发抽象（已做） |
| **G6** | **真实负载与故障**：引力/IPF 流量矩阵、热点、时变（日变化）；边/整星/接触故障；故障相关性 | [10][11] | 容量感知 OD；共享 GS 容量（已做）；多故障与周期中断（部分） |
| **G7** | **规模与性能**：10⁴–10⁵ 星、多壳层、10² GS、10³–10⁵ 流；单机或少量机器，时间预算可预期 | [5][1][8] | 100k 快照 ~0.1 s（已做）；流级 50k 可达（beta 已跑）；分组级按切片+BDP 缩放（已做）；全网络分组级需编译内核或 ns-3 级实现（不做） |
| **G8** | **基准化与统计严谨**：IETF ISTN 方法学的指标（tail RTT p90/95/99、传输效率、缓冲时延占比、>180 s 测试、按终端类型）；多次运行/区间 | [14][12] | 结果表内置这些列；给出多次运行或相位集的分位区间（当前多为单次确定性运行，待补） |
| **G9** | **以测量校准**：用 Starlink/WetLinks 等实测（RTT/吞吐分布、15 s 周期、切换突发丢包）校准仿真与参数 | [10][11][12][13][7] | 仿真输出的时延/丢包/吞吐分布与指定测量数据集对照表；误差与差异解释（待补） |
| **G10** | **可观测性与可解释**：逐跳/队列/cwnd/丢包原因轨迹、解析守恒核对、可视化、Web 界面、自动报告 | [1][3][5] | 每类实验有 summary+行级 JSON；Web 界面与手册（已做）；逐事件 trace 与剖面（部分） |
| **G11** | **系统级与空间环境**：在轨计算/功耗/热/存储；3GPP NTN（透明/再生、TA/Doppler/HARQ）；DTN；可选在轨处理 | [6][3][15][16] | 与 TR 38.821 参考参数对齐的 NTN 场景；功耗/热模型（未做，高成本） |
| **G12** | **工程可用性**：零/低依赖、配置驱动、CLI+API+UI、文档与手册、测试、确定性、开源与数据 DOI | [14][1][5] | `pytest` 全绿（P1 12 / P2 8 / P3 31）；一条命令复现；用户手册与 Web UI（已做）；开源发布与 DOI（部分：PB 数据已上 Zenodo） |

**优先级（按文献中的使用频度与我们当前阶段）**：P0 = G1, G2, G4, G5（抽象+真栈回放）, G7（流级+切片）, G8（指标）, G10；P1 = G3（contact plan/CGR）、G6（时变流量/多故障）、G9（校准）、G12（发布）；P2 = G11（系统级）、实时/数字孪生。

---

## 5. 用户需求清单（NEED）与验收

| ID | 角色 | 需求（用户语言） | 验收标准 | 我们现状 |
|---|---|---|---|---|
| N1 | 研究者 | "给我一组真实星座（可追溯到 TLE 快照），能重跑出一致的地图/接触/时延" | 快照哈希 + 重跑一致 + 接触表删失标注 | ✅ 满足（P1；PB 方法学） |
| N2 | 研究者 | "能把新路由协议以插件接进去，在 50k/100k 量级上比较" | 路由插件接口 + 场景配置 + 对比表 | ✅ 基本满足（P2 六协议；50k beta 部分待重跑） |
| N3 | 研究者 | "我想看 TCP/QUIC/MPQUIC 在切片上的分组行为，而不只是流体近似" | 切片分组级 + 真实/忠实传输模型 + 守恒核对 | ✅ 抽象版满足；⚠ 真实内核栈回放缺失（L4） |
| N4 | 研究者 | "切换/接触中断时 TCP 与 QUIC 到底差在哪？DTN 值不值？" | 中断窗口 + 切换周期事件 + RTO/PTO/恢复/时延尾巴 | ✅ 部分（gamma–zeta 已有 0.25–35 s 中断与周期中断；无 15 s 重配置周期） |
| N5 | 架构师 | "给我 3 分钟看 4k 星、10 分钟看 80k 星的设计空间，并给我帕累托" | 万级星、多壳层、流级/分析、优化 | ⚠ 部分：P1 100k 快照 0.1 s、P2 50k 流级；无多壳层优化器 |
| N6 | 架构师 | "容量别只给固定 Gbps——按距离、频段、天线、天气推" | 链路预算模型 + 天气衰减 + 可校准 | ❌ 缺失（配置速率代理，PB 已披露） |
| N7 | 运营商 | "给我真实星座 + 真实地面站 + 业务矩阵下的区域 KPI 与故障影响" | 可导入 TLE/GS/流量 + 故障集 + 区域统计 | ⚠ 部分（TLE+GS+IPF；无真实流量数据/区域 KPI 报表） |
| N8 | 运营商 | "切换/重配置对业务的短时影响有多大？" | 15 s 周期模型 + 业务时延抖动 | ❌ 缺失（K3 有周期中断，但不是实测口径） |
| N9 | 芯片/设备商 | "把真实 Linux TCP/QUIC（CUBIC/BBR）跑在我的参数上" | 容器/命名空间 + tc/netem 回放 + 真实栈指标 | ❌ 缺失（路线图 H1） |
| N10 | 标准/测试 | "按 IETF ISTN 方法学出基准表：p90/95/99 RTT、传输效率、缓冲时延占比、>180 s 测试" | 指标齐全 + 隔离环境 + 动态丢包/时延 | ❌ 缺失（易补：指标与流程） |
| N11 | 标准/测试 | "NTN 参考参数对得上 3GPP TR 38.821 吗？" | 600/1200 km、25.76 ms、24 ppm、0.27 ppm/s、TA/Doppler | ❌ 缺失（NTN 场景未做） |
| N12 | DTN/容断用户 | "给我接触计划驱动的 CGR/存储-转发，而不是只有 TCP" | contact plan 导出、CGR/TEG 路由、BPv7/LTP 抽象 | ⚠ 部分（P3 dtn 抽象 + outages；P2 无 CGR 标准实现/无 BPv7） |
| N13 | 所有用户 | "结果要可解释、可复现、有手册和界面" | 测试、手册、Web UI、脚本可续跑 | ✅ 满足（31 项 P3 测试、`用户手册.md`、`python3 -m leo_p3.webapp`） |
| N14 | 系统研究者 | "在轨计算/能耗/热会改变结论吗？" | 功耗/热/计算模型、在轨处理仿真 | ❌ 缺失（RHONE 类，高成本，可暂缓） |
| N15 | 所有用户 | "结论有没有被真实测量校准？" | 与 WetLinks/Starlink 统计对照 | ❌ 缺失（路线图 H2） |

---

## 6. 主流平台能力矩阵与我们的位置

> 只填有出处的事实；"—"表示来源未明确说明。开源情况以论文/GitHub 为准。

| 平台（年份） | 类型 | 报告规模 | 真实协议栈 | 轨道/TLE | 接触/失效建模 | 实时 | 开源 |
|---|---|---|---|---|---|---|---|
| Hypatia (2020) [1][8] | 分组级 ns-3 + 预计算 | 千星级（Starlink/Kuiper/Telesat 设计） | ns-3 TCP/UDP（近似） | 合成 + TLE（satgenpy） | 动态拓扑/链路上下线 | 否 | 是（GitHub） |
| StarPerf (2020/2.0) [3] | 分析/流级 + 设计 | 星座缩放（数千星） | 无（流量/传播级） | TLE/合成 | 区域性能画像 | 否 | 是（GitHub） |
| StarryNet (2023) [2][7] | 容器仿真（Docker） | 数百–上千星（单/多机） | Linux 内核（真实） | 开放星座数据/数字孪生 | 动态星座 + 真实用户代码 | 否 | 是 |
| xeoverse (2024) [4] | Mininet 轻量 VM | 大型 LEO（论文） | Linux 内核（真实） | 预计算星座/路由 | 只更新变化 ISL | 是（1 s = 1 s） | 据综述未公开 |
| RHONE (2025) [6] | Docker 仿真 + 遥测模型 | ~700 星/节点 | 用户程序 + 功耗/热模型 | 真实遥测驱动 | 卫星 COTS 对齐 + 失效 | 否 | — |
| LEOCraft (2025) [5] | 流级 LP + 设计优化 | 3,888 星 2.5 min；评测至 83k 星/1k GS | 无（多商品流） | 自动生成 TLE（6 壳层参数） | 路由/容量建模 | 否 | 是（MIT） |
| ns-3-leo [8] | 分组级 ns-3（无预计算） | 千星级 | ns-3 TCP/UDP | ns-3 轨道 | AODV 动态路由、链路变化 | 否 | 是 |
| Celestial / OpenSN [7] | 微虚机 / 容器仿真 | 千星级（受限） | 真实栈 | 星座数据 | 动态 | 否 | 是 |
| **LEO-Sim（本仓库）** | **流级 K2 + 切片分组 K3 抽象；轨道/拓扑 P1** | **100k 快照 0.1 s；50k 流级（beta）；切片分组（TCP/QUIC/MPQUIC/DTN 抽象）** | **抽象（无内核栈；L4 回放待做）** | **TLE（前缀/完整）+ Walker，SGP4 + J2** | **边/整星故障 + P1 接触间隙 outages + 周期中断** | **否** | **本地代码；PB 数据已 Zenodo 归档** |

**位置判断**：我们与 Hypatia 的差别是"不依赖 ns-3，用跨尺度（流级→切片）换可解释性与速度"；与 StarryNet/xeoverse/RHONE 的差别是"不追求容器/真实栈，而是抽象传输模型 + 解析可核对"；与 LEOCraft/StarPerf 的差别是"不仅给容量/时延，还给分组级传输动力学"。因此**我们不是仿真器（emulator）的竞争者，而是"模拟（simulation）侧的方法学与传输切片"的补位者**——最自然的演进是把 L4 真实栈回放接上（成为 sim ↔ emulation 的桥），并把接触计划/CGR 与 IETF 指标接上，形成从"真实星座→路由→传输基准"的端到端链路。

---

## 7. 对照我们的 LEO-Sim：现状与差距清单

**已经做到的（对应 G1–G12 编号）**

1. G1：P1 冻结 TLE 快照（前缀 5,952 / 完整 10,532）+ SATCAT 过滤 + SGP4 校验 + Walker 对照；PB 论文把"目录完整性反转结论"作为方法学发现给出 [19]。
2. G2（几何部分）：kNN 候选 + 范围/遮挡/角速度/终端数过滤 + 捕获/释放时延 + GSL 仰角/天线分配 + 接触区间（含 right-censored）。无 RF/链路预算/天气/Doppler。
3. G4：K2（流体队列、多 epoch）→ K3（切片、FIFO、残差、逐跳传播）的跨尺度耦合；alpha 里对饱和吞吐做了逐字节解析复算（误差 <0.03%），这是文献中少见的跨层一致性核对。
4. G5（传输）：TCP-SACK、QUIC（RFC 9002 风格）、MPQUIC（round_robin / min_rtt / redundant）、DTN 存储转发；pacing；PTO 上限；RTO 清空 scoreboard 顺序重传；SACK/时间阈值丢包。31 项测试 + 可断点续跑驱动。
5. G3/G6（部分）：`LinkSpec.outages`（P1 接触表驱动：531 个间隙前缀 / 1,403 个间隙完整目录）、周期中断、DTN 保管存储；边/整星故障（P2-beta）。
6. G10/G12：Web 界面（4 视图 + 在线试跑）、`用户手册.md`、8 阶段报告、89 次保存运行。

**差距（按优先级）**

| 优先级 | 差距 | 对应目标/需求 | 建议动作 |
|---|---|---|---|
| **P0** | 没有真实协议栈（L4）：所有传输结论是抽象模型 | G5/N3/N9 | 做"L4 回放切片"：从 slice spec + outages 生成 `tc`/`netem` 脚本；在 Linux netns 中跑 `iperf3`（CUBIC/BBR）与 `quiche`/`msquic`；对照抽象模型（见 H1） |
| **P0** | 无 IETF ISTN 指标（p90/95/99 RTT、传输效率、缓冲时延占比、>180 s 测试、按终端类型） | G8/N10 | 在驱动与 Web 中增加这些列；把单次运行扩展为相位/参数集成给区间 |
| **P0** | 统计：单次确定性运行，无置信区间 | G8 | 随机化起点/初始 cwnd/响应相位，跑 5–20 次给分位；或引入确定性种子集成 |
| **P1** | 无链路预算/PHY/Doppler/天气：容量是配置代理 | G2/G11/N6/N11 | 加"几何→SNR→容量"轻量模型（FSPL + ITU 雨衰 + 天线增益），与 3GPP TR 38.811/38.821 参数对齐；Doppler/TA 作为标签字段 |
| **P1** | 路由：无 TEG/CGR/接触计划；无分布式协议；无真实切换周期 | G3/G6/N4/N8/N12 | 导出 contact plan；实现 SABR 风格 CGR 与 TEG 基线；加 15 s 周期/12 s 开关的切换模型（StarQUIC 可复现实验） |
| **P1** | 无测量校准 | G9/N15 | 用 WetLinks/Starlink 统计（RTT 分布、>25% 测量含丢包、突发长度、15 s 周期）对 K3 的时延/丢包/切换实验做对照 |
| **P1** | 流量模型简单（引力+IPF，无日变化/应用层） | G6/N7 | 加入时变需求（昼夜曲线）、应用流（视频/网页）与热点迁移 |
| **P2** | 无实时/数字孪生/遥测同步 | G11/N14 | 暂缓；可先做"轨迹导出供 StarryNet/xeoverse 用"的互操作 |
| **P2** | 无在轨计算/能量/热 | G11/N14 | 高成本；仅在需要空间计算类论文时按 RHONE 思路加轻量模型 |
| **P2** | 开源/发布：代码未整体发布（PB 数据/代码已上 Zenodo） | G12 | 整理 P1–P3 单仓 + 许可证 + 复现脚本，版本 tag |
| **长期** | 全网络分组级（非切片）与 100k 分组级 | G7 | 与 Hypatia/LEOCraft 互操作或引入编译内核；保持"切片 + 缩放"作为可承受路径 |

---

## 8. 对原方案五条约束的再审视

原约束（2026-12 设计时确定）：① 单机 64 核/256 GB；② v1 必须吃真实 TLE；③ TCP/QUIC/MPQUIC 主线、DTN 补充；④ 要真实协议栈切片、不做硬件在环；⑤ 100k 作压力包线，v1 硬目标 50k 全流程，100k 验收延后。

对照调研的结论：

- ① 合理且有余量：文献里"单机大尺度"靠流级/并行（LEOCraft 83k 星在桌面级完成；我们的 100k 快照 0.1 s），而容器仿真单机只到几百–上千星（StarryNet 1,584 星场景评测中跑不动、RHONE 700 星/节点）。→ 继续把"流级大尺度 + 切片分组"作为主路线是正确的。
- ② 正确且比多数工具更严格：多数平台支持合成星座即可，我们强制真实 TLE 并做了方法学审计（PB），这是差异化。
- ③ 与 2024–2025 的焦点一致：QUIC 是卫星传输研究热点（StarQUIC、MQTT over QUIC、IETF 草案把 RFC 6349 扩到 QUIC），DTN 作为补充（BPv7/SABR/ION/HDTN）也符合"容断场景"定位。→ 建议在 beta 之后**补上 CUBIC/BBR 与 handover-aware 变体**，因为文献显示拥塞控制选择（如 BBRv1 vs BBRv2）在真实 Starlink 上差异显著 [12]。
- ④ 尚未兑现：这是当前与文献主流（StarryNet/xeoverse/RHONE 都跑真实栈）最大的差距。建议用一个**可回放的切片**（tc/netem + Linux 协议栈）而不是全网络 emulator 来兑现约束 ④：代价小、直接对接 IETF 基准草案。
- ⑤ 与文献一致：50k 流级完全可行（LEOCraft 83k 说明流级/分析级可达），但要注意 P2-beta 的 S5/S6 重跑仍未完成；"100k 验收延后"保留。

---

## 9. 建议路线图（按投入产出比排序）

### H1（0–4 周，投入 1–2 人周）：把"基准化 + 真实栈回放"补上
1. **L4 回放切片**（对应 N3/N9，G5）：`scripts/l4_replay_gen.py` 从 slice spec + outages 生成两份 `tc netem` 配置（正向/反向，传播时延、速率、10 ms 队列、周期性 down/up）与命令清单；在 netns/veth 中跑 `iperf3 -C cubic/bbr` 与 `quiche`（或 `msquic`），输出与 K3 同名字段。验收：同一 gap 序列下抽象 vs 真实栈的排序与量级一致（阈值先定方向一致、量级 ±2×）。
2. **ISTN 指标列**（N10，G8）：在驱动汇总中加入 `rtt_p90/p95/p99`、`transfer_efficiency`（1 − 重传/发送）、`buffer_delay_pct`（逐秒基线），测试时长可配（可选 >180 s 的简化流）；Web 结果页同步显示。
3. **集成与区间**（G8）：对 alpha/beta/gamma 的关键对照各跑 5 个相位/种子变体，报告 min–max/分位。
4. **CUBIC/BBR 抽象**（N9 的中间态）：在 K3 加 CUBIC（三次曲线）与 BBR（带宽/时延估计）两个 CC 插件；与 Reno 类对比切换/队列行为。

### H2（1–3 个月）：接触计划/CGR + 切换周期 + 测量校准
1. **Contact plan & CGR/TEG**（N12，G3）：把 P1 接触表导出为 CCSDS SABR 风格 contact plan（含起止/数据率/端点）；P2 加 CGR 基线（最早到达、Yen K 短）、TEG 基线；与 SP/LoadAware 对比接触中断场景。
2. **15 s 切换周期模型**（N8，G3）：在 K3 加"GSL 切换/重配置事件"（12 s 或 15 s 边界、突发丢包 0–2 个包、RTT 抖动），复现 StarQUIC 的 handover-aware cwnd freeze 实验（预期完成时间改善方向一致）。
3. **测量校准**（N15，G9）：把 WetLinks 的统计（RTT 中位 62 ms、25%+ 测量含丢包、突发长度、15 s 周期吞吐抖动）与 K3 生成分布并列；写"校准报告"。
4. **链路预算**（N6，G2）：FSPL + 天线增益 + ITU-R 雨衰 + 距离/仰角 → 容量；用 TR 38.821 的 600/1200 km、25.76 ms、24 ppm 对表；把配置速率代理替换为可选 PHY 模型。

### H3（3–6 个月）：互操作与系统级
1. **与 Hypatia/ns-3 互操作**：导出星座 TLE/路由轨迹/接触计划给 ns-3（或 Hypatia 的 satgenpy 格式），做"同一场景 K3 抽象 vs ns-3 分组"的对照；或反过来导入 Hypatia 的路由/时延轨迹做切片输入。
2. **实时/数字孪生选项**：以 xeoverse 的三条策略（预计算、只更新变化 ISL、场景相关 ISL）为参考，给 K3 做实时模式原型；或与 StarryNet 的星座 JSON 对接。
3. **系统级轻量模型**：按 RHONE 思路加 CPU/内存/能耗标签（不上遥测），用于在轨处理/能耗攻击类问题；3GPP NTN 透明/再生链路参数表。
4. **性能**：事件内核用 C++/Rust 重写或按 LEOcraft 的进程并行，把"未缩放切片"（57 Gbps、BDP 650k 分组）的短时运行时间压到分钟级。

---

## 10. 结论（给项目决策的三句话）

1. **文献与标准对我们的方向给出了确认**：真实 TLE + 终端受限几何 + 流级大尺度 + 切片分组传输 + DTN 补充，与 2023–2026 的共识（数据真实、跨保真度、真实栈/基准化、测量校准）一致；我们的"流级→切片"跨尺度路线在"保真度—规模—成本"三角中占了"可解释的中间点"，无需与容器仿真器正面竞争。
2. **最紧迫的两个缺口是"真实协议栈回放（L4）"与"ISTN 基准指标/统计区间"**——它们投入小、直接对应 2024–2026 的标准草案与审稿关注点，应在下一增量完成；随后按"接触计划/CGR、15 s 切换模型、测量校准、链路预算"的顺序补齐 P1 级需求。
3. **长期应把自身定位成 sim↔emulation 的桥**：向上导出 contact plan/TLE/轨迹给 ns-3/Hypatia/StarryNet，向下用真实内核栈回放校验抽象模型；系统级（功耗/热/在轨计算、数字孪生）按论文需要再投入。

---

## 11. 参考文献与来源

**平台与综述**

1. S. Kassing, D. Bhattacherjee, A. B. Águas, J. E. Saethre, A. Singla. *Exploring the "Internet from space" with Hypatia.* ACM IMC 2020. https://dl.acm.org/doi/10.1145/3419394.3423635 ；代码：https://github.com/snkas/hypatia ；PDF：https://bdebopam.github.io/papers/imc2020-hypatia.pdf
2. Z. Lai et al. *StarryNet: Empowering Researchers to Evaluate Futuristic Integrated Space and Terrestrial Networks.* USENIX NSDI 2023. https://www.usenix.org/conference/nsdi23/presentation/lai-zeqi ；PDF：https://www.usenix.org/system/files/nsdi23-lai-zeqi.pdf
3. Z. Lai et al. *StarPerf: Characterizing Network Performance for Emerging Mega-Constellations.* IEEE ICNP 2020. https://ieeexplore.ieee.org/abstract/document/9259357 ；2.0：https://github.com/SpaceNetLab/StarPerf_Simulator
4. M. M. Kassem, N. Sastry. *xeoverse: A Real-time Simulation Platform for Large LEO Satellite Mega-Constellations.* IFIP/IEEE Networking 2024. https://arxiv.org/abs/2406.11366 ；项目页：https://netsys.surrey.ac.uk/softwares/xeoverse/index.html
5. S. Basak, S. Pal, D. Bhattacherjee. *LEOCraft: Towards Designing Performant LEO Networks.* USENIX ATC 2025. https://www.usenix.org/conference/atc25/presentation/basak ；PDF：https://bdebopam.github.io/papers/atc25_leocraft.pdf
6. L. Wang et al. *Emulating Space Computing Networks with RHONE.* USENIX ATC 2025. https://www.usenix.org/conference/atc25/presentation/wang-liying ；PDF：https://www.usenix.org/system/files/atc25-wang-liying.pdf
7. V. Cionca, F. Szabo, S. Vasilev, D. Smyth. *An experimental evaluation of satellite constellation emulators.* arXiv:2604.04498 (2026). https://arxiv.org/abs/2604.04498
8. *A Comprehensive Review of ns-3-Based Simulation Frameworks for LEO Satellite Constellations: Capabilities and Limitations.* Software: Practice and Experience, 2025. https://onlinelibrary.wiley.com/doi/10.1002/spe.70001
9. 数字孪生：*Digital Twin Satellite Networks: A Paradigm for Intelligent, Efficient, and Resilient Operations.* arXiv:2608.12865. https://arxiv.org/abs/2608.12865 ；*A Survey of Key Technologies for Satellite Swarm Collaboration toward Space Cloud.* 电子与信息学报（JEIT）, 2026. https://jeit.ac.cn/en/article/doi/10.11999/JEIT261398

**测量与传输**

10. N. Mohan et al. *A Multifaceted Look at Starlink Performance.* ACM WWW 2024, doi:10.1145/3589334.3645328. https://dl.acm.org/doi/10.1145/3589334.3645328 ；arXiv:2310.09242. https://arxiv.org/abs/2310.09242
11. E. Lanfer et al. *WetLinks: a Large-Scale Longitudinal Starlink Dataset with Contiguous Weather Data.* TMA 2024. https://arxiv.org/abs/2402.16448 ；TMA PDF：https://tma.ifip.org/2024/wp-content/uploads/sites/13/2024/05/tma2024-final10.pdf
12. V. Kamel et al. *StarQUIC: Tuning Congestion Control Algorithms for QUIC over LEO Satellite Networks.* ACM LEO-NET 2024. https://dl.acm.org/doi/10.1145/3697253.3697271 ；PDF：https://onlineacademiccommunity.uvic.ca/starlink/wp-content/uploads/sites/8876/2024/09/leonet24-victor.pdf
13. P. Richter et al. *Breaking Through the Clouds: Performance Insights into Starlink's Latency and Packet Loss.* IRTF MAPRG, IETF-123. https://datatracker.ietf.org/meeting/123/materials/slides-123-maprg-sessb-breaking-through-the-clouds-performance-insights-into-starlinks-latency-and-packet-loss-00

**标准与方法学**

14. Z. Lai, Q. Zhang, H. Li, Q. Wu, J. Li. *Benchmarking Methodology for Reliable Transport Protocols in Integrated Space and Terrestrial Networks.* IETF draft-lai-bmwg-istn-transport-01 (2024-10). https://datatracker.ietf.org/doc/draft-lai-bmwg-istn-transport/01/ ；同系列：draft-lai-bmwg-sic-benchmarking-02、draft-lai-bmwg-istn-methodology-03
15. 3GPP TR 38.811（NTN 信道/部署研究，含 Doppler/传播时延）https://www.3gpp.org/DynaReport/38811.htm ；TR 38.821（Rel-16 NTN 方案：600/1200 km、25.76 ms、24 ppm、0.27 ppm/s、预补偿/TA/HARQ/条件切换）https://www.3gpp.org/DynaReport/38821.htm
16. CCSDS 734.3-B-1 *Schedule-Aware Bundle Routing (SABR)*, 2019（= 标准化 Contact Graph Routing；contact plan、最早到达、Yen K 短路）. https://stage.tksc.jaxa.jp/ccsds/docs/files/bluebook/sis/734_3_b_1.pdf ；BPv7: RFC 9171 https://www.rfc-editor.org/rfc/rfc9171 ；LTP: CCSDS 734.1-B-1；ION/HDTN 实现见 https://ntrs.nasa.gov/api/citations/20250002486/downloads/SpaceOps_2025.pdf

**路由综述**

17. E. A. Elbehiry. *LEO Satellite Constellations Network Routing Algorithms.* 2025. https://journals.ekb.eg/article_440933_8c1efb0c4f386403b6b3263ce688b624.pdf
18. 于泓源, 张贤, 周家恩, 李学华. *低轨巨星座网络路由技术综述与展望.* 2026. https://www.iisci.net/rc-pub/front/front-article/download/172857151/lowqualitypdf/Overview%20and%20outlook%20on%20routing%20technologies%20in%20LEO%20mega-constellation%20networks.pdf

**本仓库相关工作**

19. PB 方法学论文（`papers/PB/`，IJSCN 投稿版 v0.8）：*Baseline, Censoring, and Horizon Effects in TLE-Driven Optical ISL Topology Simulations: A Methodological Case Study.* —— TLE 目录完整性/删失/选择器口径会反转真实星座与 Walker 对照的结论。
20. 本仓库 `P1_P2_工程设计总结_评审用.md`、`用户手册.md`、`P3/docs/P3_*_阶段报告.md`（alpha→zeta）。
