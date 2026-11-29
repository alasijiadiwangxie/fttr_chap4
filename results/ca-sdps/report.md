# CA-SDPS 信道干扰感知半动态节能方案仿真评估报告

## 1. 核心结论概览

基于 `ca-sdps` 分支原生实现的 `CA-SDPS`（`wifi.ap.control.policy=ca-sdps`）在线控制器，本文完成了 **4 组递进实验、共 3,460 次正式 Java 离散事件仿真（10 个独立随机种子逐包/逐脉冲配对）** 以及已有 E5 静态交叉归档数据的交叉复核，围绕**完整结算总能耗 $E_{\text{complete}}$、有效成功吞吐量 $\text{Goodput}$、端到端平均报文时延 $\bar{D}_{\text{e2e}}$** 三个核心指标得出以下四点实证结论：

1. **实证揭示无线干扰驱动能耗交叉点 $G^*(\mathcal{I})$ 发生显著“双向漂移”**：
   - 无干扰基线下，20 MHz/1 SS（`LCM`）与 80 MHz/2 SS（`HCM`）的稳态平均功率交叉点为 **$20.91\text{ Mb/s}$**（95% Bootstrap CI: $[20.84, 20.98]\text{ Mb/s}$）。
   - **发送端 CCA 忙时阻塞使交叉点左移**：35% 占空比主信道/宽带强干扰使 $G^*$ 左移 **$-1.31\text{ Mb/s}$** 至 **$19.61\text{ Mb/s}$**，次信道强干扰使 $G^*$ 左移 **$-3.29\text{ Mb/s}$** 至 **$17.63\text{ Mb/s}$**（源于等待脉冲期间报文自然聚合成更深 A-MPDU，摊薄宽带前导码与确认开销）。
   - **接收端隐蔽次信道误包使交叉点大幅右移乃至倒挂**：当次信道存在 AP 侧低于 CCA 门限而 STA 侧低 SINR 的隐蔽干扰时，宽带子块重传与超时使交叉点右移 **$+9.56\text{ Mb/s}$** 至 **$30.47\text{ Mb/s}$**（$[30.23, 30.76]\text{ Mb/s}$）；强隐蔽干扰下 HCM 全区间能耗高于 LCM。任何仅依赖到达速率的静态单/双门限均无法同时适配左右双向偏移。
2. **在线单 AP 干扰评估（实验二）兼顾左移区节能提速与右移区防误切保护**：
   - **交叉左移敏感区（`24 Mb/s`）**：在次信道 35% 强 CCA 干扰下，`CA-SDPS` 识别聚包节能收益主动升档，相对 `Fixed-Threshold (31M)` 净节能 **$1.51\% \pm 0.41\%$**（吞吐保持率 $99.97\%$）；在主信道 50% 强干扰下，相对固定门限净节能 **$2.41\% \pm 1.34\%$**、有效吞吐提升 **$+7.27\%$**，端到端平均时延从 $16.22\text{ ms}$ 压降至 **$1.35\text{ ms}$**（降幅 **91.7%**）。
   - **次信道隐蔽强误包区（`38 / 45 Mb/s`）**：固定门限与双门限因到达率越过 $31/33\text{ Mb/s}$ 盲目升入高损宽带，而 `CA-SDPS` 准确计入宽带重传成本稳守干净窄带，在 `38 Mb/s` 下（已全额计入 $0.059\text{ J}$ 辅助扫描耗能）相对固定门限**净节能 $5.25\% \pm 1.63\%$**、有效吞吐提升 **$+48.7\%$**（$38.14$ vs $25.66\text{ Mb/s}$）、平均时延从 $38.19\text{ ms}$ 骤降至 **$1.76\text{ ms}$**（降低 **$-36.44\text{ ms}$**）。
   - **轻载扫描开销边界（`15 Mb/s`）**：如实计入 LCM 周期性次信道扫描功率（$0.5\text{ W}$）后，轻载 500 ms 窗口产生约 $0.055\text{ J}$（折合 $\approx 0.11\text{ W}$）感知开销，完整能耗比零扫描的固定门限高约 $1.45\%\text{--}1.63\%$，但仍比 `Always-HCM` 省电 $1.58\%\text{--}2.65\%$，清晰界定了局部信道感知的物理成本下限。
3. **动态流量与正交消融验证（实验三）证实信道感知与回本驻留机制的必要性**：
   - 在阶梯波动叠加次信道隐蔽误包场景（`dyn-step-sec-per`）中，完整 `CA-SDPS` 相比去掉信道感知的变体（`ca-no-channel`）**净节能 $2.27\% \pm 0.26\%$**、吞吐提升 **$+19.8\%$**、平均时延降低 **$-7.44\text{ ms}$**；去掉回本与驻留防抖（`ca-no-residency`）则导致各波动场景的模式切换次数增加 $17\%\text{--}55\%$。
4. **多 SFU FTTR 光无线联合拓扑与硬件功率敏感性验证（实验四）表现稳健**：
   - 在开启 `10G pon-shared` 下行、`2.5G pon-framed` 上行与 `giant-complete-recovery` 四类 T-CONT DBA 的双向五阶段复合干扰场景下，`2-SFU` 与 `4-SFU` 全网 `CA-SDPS` 完整结算能耗全场最低（`4-SFU` 下为 $20.18\text{ J}$，相对 `Fixed-Threshold` 节能 **$1.20\% \pm 0.64\%$**、相对 `Hysteresis` 节能 **$2.91\% \pm 1.00\%$**、相对 `Always-LCM` 节能 **$3.58\% \pm 0.77\%$**、相对 `Always-HCM` 节能 **$1.43\% \pm 0.11\%$**），同时取得最高全网有效吞吐（$149.58\text{ Mb/s}$），并将端到端平均时延从固定门限的 $11.13\text{ ms}$ 降至 **$2.36\text{ ms}$**（降幅 **78.8%**）。
   - 切换至低收发功耗差的 `B3` 功率参数组且**不重新标定任何参数**时，`CA-SDPS` 在隐蔽误包与联合复合场景下分别相对固定门限净节能 **$6.63\% \pm 1.04\%$** 与 **$2.08\% \pm 0.80\%$**，验证了基于物理功耗账本直接决策的跨硬件普适性。

---

## 2. 代码实现与验证清单

### 2.1 新增与修改源码文件

- **核心策略与预测器**：
  - `src/main/java/edu/suda/fttr/energy/CaSdpsPolicy.java`：实现 20 ms 游标滑窗次信道扫描融合与 Fréchet 上下界合成、连续两周期缺口 `CAPACITY_RECOVERY` 兜底、同等需求共同排空终点完整结算能耗对账（含扫描占空比功率与高损未完尾包估算）、往返切换溢价回本校验及 $500\,\mu\text{s}$ 最小驻留 + $25\,\mu\text{J}$ 反向滞回。
  - `src/main/java/edu/suda/fttr/energy/ApModePredictor.java`、`src/main/java/edu/suda/fttr/energy/ObservedServicePrediction.java`：新增 `predictCaCandidates` 共同需求工作量与饱和容量预测接口，支持 `ca.channel` 正交消融与同刻防重入历史更新。
  - `src/main/java/edu/suda/fttr/entity/ApTrafficObserver.java`：新增只读窗口快照 `preview(...)`，避免周期决策同刻存在外部干扰边沿事件时提前关闭 C1 观测窗。
- **控制配置与仿真接入**：
  - `src/main/java/edu/suda/fttr/entity/ApModeController.java`、`src/main/java/edu/suda/fttr/entity/ApModeSwitch.java`、`src/main/java/edu/suda/fttr/entity/Sfu.java`、`src/main/java/edu/suda/fttr/config/ConfigLoader.java`、`src/main/java/edu/suda/fttr/simulator/Simulator.java`、`src/main/java/edu/suda/fttr/simulator/SimulationContext.java`、`src/main/java/edu/suda/fttr/trace/TraceLogger.java`。
- **测试与实验脚本**：
  - 单元与集成测试：`src/test/java/edu/suda/fttr/energy/CaSdpsPolicyTest.java`、`src/test/java/edu/suda/fttr/simulator/CaSdpsSimulationTest.java`。
  - 批处理实验与绘图管线：`tools/java/CaTrace.java`、`tools/ca_sdps_design.py`、`tools/ca_sdps_run.py`、`tools/plot_ca_sdps.py`。

### 2.2 自动化校验与对账结果（全部实测通过）

- **全量 JUnit 测试套件**：仓库全部单元测试与仿真集成测试（含新增 `CaSdpsPolicyTest` 4 项、`CaSdpsSimulationTest` 4 项及同刻干扰边沿回归测试）100% 通过。
- **跨分支基线对账**：使用 `682324a` 的参考 JAR 运行 `verify_ca_sdps_base.py`，既有策略在包级轨迹、PON 授权与能耗账本上与基线逐项一致。参考 JAR 的用法见 [底座说明](../../docs/base.md)。
- **正式仿真逐次硬核查（3,460/3,460 通过）**：
  1. 报文守恒：`generated == delivered_final + dropped_final`，GIANT 恢复模式下 `unsettled_final == 0`；
  2. 配对公平性：同一 `(scenario, seed)` 下所有对照策略的 `input_sha256` 与 `rf_sha256` 100% 相同；
  3. 射频与扫描能量守恒：逐状态时长积分 + 切换积分严格等于 `WIFI_AP_ENERGY` 与 `WIFI_AP_ENERGY_NETWORK` 摘要，辅助扫描耗能严格等于 `WIFI_CHANNEL_SCAN` 逐次积分；
  4. 光侧 DBA 守恒：每帧授权容量不超 `125 μs`，`budget_bytes == actual_bytes + unused_bytes`。

---

## 3. 四组核心实验关键数据汇总（10 种子均值 ± 95% CI）

### 3.1 实验一：干扰下的静态功率交叉点测定（`results/ca-sdps/suite1-crossings.csv`）

| 无线信道条件 | LCM 最大有效吞吐 (Mb/s) | HCM 最大有效吞吐 (Mb/s) | 实测功率交叉点 $G^*$ (Mb/s) | Bootstrap 95% CI (Mb/s) | 相对无干扰漂移量 $\Delta G^*$ (Mb/s) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **无干扰（`clear`）** | 70.46 | 100.44 | **20.91** | $[20.84,\ 20.98]$ | $0.00$（基准） |
| **主信道强干扰（`primary`, CCA 35%）** | 47.98 | 100.35 | **19.61** | $[19.55,\ 19.70]$ | **$-1.31$（左移）** |
| **宽带强干扰（`wide`, CCA 35%）** | 47.98 | 100.35 | **19.61** | $[19.55,\ 19.69]$ | **$-1.31$（左移）** |
| **次信道强干扰（`secondary`, CCA 35%）** | 70.46 | 100.35 | **17.63** | $[17.55,\ 17.72]$ | **$-3.29$（显著左移）** |
| **次信道隐蔽误包（`secondary-per`）** | 70.41 | 84.43 | **30.47** | $[30.23,\ 30.76]$ | **$+9.56$（显著右移）** |

### 3.2 实验二～四代表性场景三大核心指标对比（`results/ca-sdps/ca-sdps-paired.csv`）

| 实验组与代表场景 | 对照基线 | CA-SDPS $E_{\text{complete}}$ (J) | 基线 $E_{\text{complete}}$ (J) | 配对相对节能率 (%) | CA-SDPS vs 基线 Goodput (Mb/s) | CA-SDPS vs 基线 平均时延 $\bar{D}_{\text{e2e}}$ (ms) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **实验二**：`duty-secondary-015-35`（轻载扫描成本） | `Fixed-Threshold` | 4.308 | 4.245 | $-1.50 \pm 0.05$ | $14.76$ vs $14.77$ | $0.40$ vs $0.39$ |
| **实验二**：`duty-secondary-024-35`（交叉左移区） | `Fixed-Threshold` | **4.656** | 4.728 | **$+1.51 \pm 0.41$** | $24.56$ vs $24.57$ | $0.70$ vs $0.55$ |
| **实验二**：`duty-primary-024-50`（主信道高压区） | `Fixed-Threshold` | **4.589** | 4.705 | **$+2.41 \pm 1.34$** | **$24.55$** vs $22.90$ | **$1.35$** vs $16.22$ |
| **实验二**：`hidden-sec-per-038-strong`（隐蔽误包） | `Fixed-Threshold` | **5.390** | 5.692 | **$+5.25 \pm 1.63$** | **$38.14$** vs $25.66$ | **$1.76$** vs $38.19$ |
| **实验二**：`hidden-sec-per-045-strong`（隐蔽误包） | `Fixed-Threshold` | **5.764** | 6.070 | **$+4.90 \pm 2.85$** | **$42.36$** vs $24.99$ | **$13.10$** vs $71.01$ |
| **实验三**：`dyn-step-sec-per`（动态阶梯+误包） | `Fixed-Threshold` | **4.727** | 4.769 | **$+0.87 \pm 0.16$** | **$24.20$** vs $21.99$ | **$2.12$** vs $7.40$ |
| **实验三**：`dyn-step-sec-per`（信道感知消融） | `ca-no-channel` | **4.727** | 4.837 | **$+2.27 \pm 0.26$** | **$24.20$** vs $20.21$ | **$2.12$** vs $9.56$ |
| **实验三**：`dyn-overload-pri-cca`（动态主干扰过载） | `Fixed-Threshold` | 4.731 | 4.722 | $-0.19 \pm 0.30$ | $33.37$ vs $33.36$ | **$7.00$** vs $9.51$ |
| **实验四**：`joint-2sfu-38-mixed`（2-SFU 光无线复合） | `Fixed-Threshold` | **10.110** | 10.240 | **$+1.26 \pm 1.01$** | **$75.00$** vs $73.58$ | **$2.26$** vs $10.53$ |
| **实验四**：`joint-4sfu-38-mixed`（4-SFU 光无线复合） | `Fixed-Threshold` | **20.177** | 20.424 | **$+1.20 \pm 0.64$** | **$149.58$** vs $146.90$ | **$2.36$** vs $11.13$ |
| **实验四**：`joint-4sfu-38-mixed`（对比双门限滞回） | `Hysteresis` | **20.177** | 20.786 | **$+2.91 \pm 1.00$** | **$149.58$** vs $146.29$ | **$2.36$** vs $8.56$ |
| **实验四**：`b3-joint-2sfu-38-mixed`（B3 功率敏感性） | `Fixed-Threshold` | **8.503** | 8.685 | **$+2.08 \pm 0.80$** | **$74.94$** vs $73.58$ | **$2.30$** vs $10.53$ |
| **实验四**：`b3-hidden-sec-per-038-strong`（B3 功率） | `Fixed-Threshold` | **4.340** | 4.649 | **$+6.63 \pm 1.04$** | **$38.14$** vs $25.66$ | **$1.76$** vs $38.19$ |

> [!NOTE]
> **关于慢档容量兜底模块（`ca.capacity`）触发机理的补充说明**  
> 在 12 V 实测功率组下，由于稳态能耗交叉点位于 $17.6\text{--}20.9\text{ Mb/s}$，远低于 LCM 物理饱和容量（$48\text{--}70\text{ Mb/s}$），单向纯下行过载阶梯流在越过 $20\text{ Mb/s}$ 的首个周期即被完整结算能耗对比（`ECONOMICAL_SWITCH`）提前升入 HCM，无需等待两周期容量缺口累积；而在多 SFU 双向光无线复合竞争场景（`joint-2sfu/4sfu-38-mixed`）中，突发双向队列积压使 `CAPACITY_RECOVERY` 场均触发 $1.3\text{--}2.4$ 次，发挥了预期的防拥塞兜底作用。

---

## 4. 生成结果文件与图表索引

- **统计数据表（`results/ca-sdps/`）**：
  - `suite1-crossover-seeds.csv`、`suite1-crossings.csv`：实验一五类信道条件逐种子静态扫描与交叉点 Bootstrap 置信区间。
  - `ca-sdps-seeds.csv`：实验二～四全部 3,020 次在线对比与消融实验逐种子原始对账记录。
  - `ca-sdps-summary.csv`：各场景 $\times$ 策略的三大核心指标均值、95% CI 及机理诊断统计。
  - `ca-sdps-paired.csv`：`CA-SDPS` 相对全部基线及消融变体的逐种子配对差值与有效节能判定表。
- **核心学术图表（`results/ca-sdps/figures/`，均提供 320 DPI `.png` 与矢量 `.svg`）**：
  1. `01-static-crossover-drift.{png,svg}`：静态功率差曲线、时延–吞吐饱和曲线与交叉点 $G^*$ 双向漂移实证图。
  2. `02-interference-three-metrics.{png,svg}`：干扰占空比扫描与隐蔽次信道误包下的三大核心指标对比图。
  3. `03-dynamic-and-ablation.{png,svg}`：动态波动流量与三模块正交消融实验三指标对比图。
  4. `04-fttr-joint-and-sensitivity.{png,svg}`：多 SFU FTTR 光无线联合验证与 B3 功率参数敏感性三指标对比图。

## 5. 一键复现命令

在仓库根目录切到 `ca-sdps` 分支后执行。

```powershell
# 1. 运行单元测试并打包主仿真器 JAR
mvn package

# 2. 运行底座短场景核查
python -B tools/verify_ca_sdps_base.py

# 3. 复跑到独立实验包，并在同一包内绘图
$experiment = "results/$(Get-Date -Format yyyyMMdd-HHmmssfff)-ca-sdps-replay"
python -B tools/ca_sdps_run.py --phase formal --workers 12 --output $experiment
python -B tools/plot_ca_sdps.py --data $experiment
```

单独复跑实验一时，使用新的实验目录。绘图脚本会读取该目录中的静态交叉表，并将图表写到同目录的 `figures/`。该次报告也放在同目录。

```powershell
$experiment = "results/$(Get-Date -Format yyyyMMdd-HHmmssfff)-experiment-1"
python -B tools/ca_sdps_run.py --suite 01-crossover --output $experiment
python -B tools/plot_ca_sdps.py --data $experiment
```
