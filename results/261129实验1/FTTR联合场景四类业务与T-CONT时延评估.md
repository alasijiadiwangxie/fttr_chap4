# FTTR 光无线联合场景：VO/VI/BE/BK 四类业务与光侧 T-CONT 1–4 端到端时延评估报告

## 1. 核心结论（先说结果）

基于 `ca-sdps` 分支的 **400 次正式双向光无线联合 Java 离散事件仿真**（覆盖 `2-SFU` 与 `4-SFU`、五阶段复合干扰与五阶段强 CCA 干扰、`12 V` 论文功率与 `B3` 硬件功率，10 个独立随机种子逐包配对），我们将每一跳数据包严格按物理边界拆分为**无线 EDCA 段**与**光侧 PON/T-CONT 段**（`VO→T-CONT 1`、`VI→T-CONT 2`、`BE→T-CONT 3`、`BK→T-CONT 4`，逐包满足 $\tau_{\text{optical}} + \tau_{\text{wireless}} \equiv \tau_{\text{e2e}}$），得出三项核心结论：

1. **光无线双层优先级严格保序（`VO < VI < BE < BK`）**：
   - 在全部联合场景与策略下，端到端时延均严格服从 `VO (T-CONT 1) < VI (T-CONT 2) < BE (T-CONT 3) < BK (T-CONT 4)`。
   - **光侧 GIANT DBA 差异化服务清晰可见**（以 `4-SFU` 复合干扰上行为例）：
     - **`VO → T-CONT 1`（固定带宽）**：每 `125 μs` 光帧固定下发授权，免去 REPORT–BWmap 往返等待，光侧平均时延仅 **`0.076 ms`（约 `76 μs`）**；
     - **`VI → T-CONT 2`（保证带宽）**、**`BE → T-CONT 3`（保证+非保证剩余带宽）**、**`BK → T-CONT 4`（尽力而为带宽）**：需经历上行状态报告与跨帧动态带宽分配，光侧平均时延稳定在 **`1.18 – 1.26 ms`**，未发生光侧拥塞失控。
2. **复合干扰下（含次信道隐蔽误包 + 主/次 CCA，`joint-4sfu-38-mixed`），`CA-SDPS` 全面压低四类业务端到端时延，同时实现全场最低能耗（`20.18 J`）与最高吞吐（`149.58 Mb/s`）**：
   - 相对 **`Fixed-Threshold (31M)`**，`CA-SDPS` 将双向端到端平均时延在四类业务上同步压降：
     - **`VO (T-CONT 1)`**：`0.513 ms` → **`0.419 ms`**（降低 **`18.3%`**，远低于毫秒级语音敏感线）；
     - **`VI (T-CONT 2)`**：`1.449 ms` → **`1.083 ms`**（降低 **`25.2%`**）；
     - **`BE (T-CONT 3)`**：`14.183 ms` → **`2.659 ms`**（暴降 **`81.3%`**，下行 BE 从 `18.78 ms` 压至 `2.80 ms`，上行 `T-CONT 3` 从 `3.57 ms` 压至 `2.35 ms`）；
     - **`BK (T-CONT 4)`**：`30.339 ms` → **`6.983 ms`**（暴降 **`77.0%`**，上行 `T-CONT 4` 从 `12.39 ms` 压至 `5.32 ms`）。
   - 相对 **`Always-HCM`**：虽然 `Always-HCM` 在轻载/CCA 段时延也低，但在隐蔽误包阶段其下行 `BE` 交付率跌至 **`93.15%`**（丢弃近 7% 报文），而 `CA-SDPS` 四类业务总交付率保持在 **`98.96% – 99.81%`**，兼顾低时延与高可靠交付。
3. **纯强 CCA 阻塞过载场景（`joint-4sfu-55-cca`）揭示无线队列对低优先级业务的保护性隔离**：
   - 当单 AP 负载达 `55 Mb/s` 且叠加主/次信道强 CCA 脉冲时，高优先级 `VO`（`0.490 ms`）与 `VI`（`1.255 ms`）依然保持约 `0.5–1.3 ms` 的极低时延；排队压力被 EDCA 与 T-CONT 机制隔离在 `BE`（`19.03 ms`）与 `BK`（`37.72 ms`），且明显优于死守慢档的 `Always-LCM`（`BE 146.66 ms`、`BK 161.18 ms`）。

---

## 2. 拓扑、映射契约与拆解口径

- **无线 EDCA ↔ 光侧 T-CONT 一一映射**（见 [ca_sdps_design.py](../../tools/ca_sdps_design.py)）：
  - `VO`（500 B，占比 7%）$\leftrightarrow$ **`T-CONT 1`**（`si=1` 帧，每帧固定授权 `1200 B`）
  - `VI`（1000 B，占比 12%）$\leftrightarrow$ **`T-CONT 2`**（`si.max=1` 帧，保证带宽 `2400 B`）
  - `BE`（1500 B，占比 74%）$\leftrightarrow$ **`T-CONT 3`**（保证 `2400 B / 2帧` + 剩余带宽 `2400 B / 1帧`）
  - `BK`（1200 B，占比 7%）$\leftrightarrow$ **`T-CONT 4`**（纯尽力而为剩余带宽 `12000 B / 1帧`）
- **逐包两段时延精确定义**（见 [ca_sdps_run.py](../../tools/ca_sdps_run.py)）：
  - **下行（`DL`，占比 70%，MFU $\to$ 10G 共享 PON $\to$ SFU $\to$ Wi-Fi $\to$ STA）**：
    - 光侧段 $\tau_{\text{optical}} = t_{\text{SFU\_ARRIVAL}} - t_{\text{MFU\_ARRIVAL}}$（10G 串行化 + `10 μs` 光纤传播，均值约 **`0.0104 – 0.0112 ms`**）；
    - 无线段 $\tau_{\text{wireless}} = t_{\text{STA\_DELIVERED}} - t_{\text{SFU\_ARRIVAL}}$。
  - **上行（`UL`，占比 30%，STA $\to$ Wi-Fi $\to$ SFU T-CONT 1–4 $\to$ 2.5G GIANT PON $\to$ MFU）**：
    - 无线段 $\tau_{\text{wireless}} = t_{\text{TCONT\_ENQUEUE}} - t_{\text{STA\_ARRIVAL}}$（STA 侧 EDCA 排队、竞争与无线传输）；
    - 光侧段 $\tau_{\text{optical}} = t_{\text{MFU\_DELIVERED}} - t_{\text{TCONT\_ENQUEUE}}$（SFU 的 `T-CONT 1–4` 队列等待 GIANT DBA 授权 + 2.5G 光上行传输 + `10.025 μs` 传播）。

---

## 3. 代表性联合场景实测数据表（10 种子均值 ± 95% CI）

### 3.1 `4-SFU` 五阶段复合干扰（`joint-4sfu-38-mixed`，双向总表 `direction=BOTH`）

| 业务类别（对应光侧容器） | `Always-LCM` (ms) | `Always-HCM` (ms) | `Fixed-Threshold (31M)` (ms) | `Hysteresis (21/33M)` (ms) | **`CA-SDPS`（本文，ms）** | `CA-SDPS` 相对 `Fixed` 降幅 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`VO`（`T-CONT 1`）** | `0.529 ± 0.014` | `0.372 ± 0.007` | `0.513 ± 0.011` | `0.468 ± 0.020` | **`0.419 ± 0.011`** | **`-18.3%`** |
| **`VI`（`T-CONT 2`）** | `1.462 ± 0.047` | `0.959 ± 0.016` | `1.449 ± 0.045` | `1.255 ± 0.057` | **`1.083 ± 0.022`** | **`-25.2%`** |
| **`BE`（`T-CONT 3`）** | `17.600 ± 1.363` | `2.932 ± 0.295`* | `14.183 ± 1.909` | `11.244 ± 1.842` | **`2.659 ± 0.190`** | **`-81.3%`** |
| **`BK`（`T-CONT 4`）** | `35.138 ± 7.125` | `3.889 ± 0.266`* | `30.339 ± 2.043` | `20.364 ± 4.919` | **`6.983 ± 1.259`** | **`-77.0%`** |

*\*注：`Always-HCM` 在次信道隐蔽强误包阶段发生重传超限丢包，其下行 `BE` 交付率仅 `93.15%`（仅已成功包计入时延）；`CA-SDPS` 下行 `BE` 交付率为 `98.64%`，双向总交付率为 `98.96%` 且双向 `BE` 平均时延（`2.659 ms`）仍低于 `Always-HCM`（`2.932 ms`）。*

### 3.2 `4-SFU` 复合干扰上行 `UL` 无线段 vs 光侧 `T-CONT 1–4` 段拆解（`joint-4sfu-38-mixed, direction=UL`）

| 上行业务与 T-CONT 类型 | `Fixed-Threshold`：无线 + 光侧 = 总上行 (ms) | `Hysteresis`：无线 + 光侧 = 总上行 (ms) | **`CA-SDPS`：无线 + 光侧 = 总上行 (ms)** | 机理说明 |
| :--- | :---: | :---: | :---: | :--- |
| **`UL VO`（`T-CONT 1`）** | `0.496 + 0.074 = 0.570` | `0.442 + 0.075 = 0.517` | **`0.399 + 0.076 = 0.475`** | `T-CONT 1` 固定每帧授权，光侧仅 `~76 μs`；`CA-SDPS` 加速无线接入再省 `~97 μs` |
| **`UL VI`（`T-CONT 2`）** | `1.022 + 1.228 = 2.250` | `0.855 + 1.222 = 2.077` | **`0.686 + 1.211 = 1.896`** | 光侧保证带宽稳定在 `1.21 ms`；`CA-SDPS` 将无线段从 `1.02 ms` 压至 `0.69 ms` |
| **`UL BE`（`T-CONT 3`）** | `2.323 + 1.246 = 3.569` | `1.950 + 1.226 = 3.176` | **`1.161 + 1.184 = 2.345`** | 消除无线慢档拥塞与宽带碰撞重传，无线段腰斩 **`-50.0%`**，光侧同步略降 |
| **`UL BK`（`T-CONT 4`）** | `11.110 + 1.278 = 12.388` | `8.931 + 1.257 = 10.188` | **`4.063 + 1.262 = 5.325`** | 无线信道腾出空口余量后，最低优先级 `BK` 无线排队从 `11.11 ms` 骤降至 **`4.06 ms`** |

### 3.3 其他联合场景双向端到端平均时延速览（`direction=BOTH`，单位 ms）

| 场景名称 | 策略 | `VO (T-CONT 1)` | `VI (T-CONT 2)` | `BE (T-CONT 3)` | `BK (T-CONT 4)` | 全网总能耗 (J) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `joint-2sfu-38-mixed`（12V） | `Fixed-Threshold` | 0.508 | 1.262 | 13.953 | 24.961 | 10.240 |
| `joint-2sfu-38-mixed`（12V） | **`CA-SDPS`** | **0.430** | **0.930** | **2.689** | **5.800** | **10.110** |
| `b3-joint-2sfu-38-mixed`（B3） | `Fixed-Threshold` | 0.508 | 1.262 | 13.953 | 24.961 | 8.685 |
| `b3-joint-2sfu-38-mixed`（B3） | **`CA-SDPS`** | **0.426** | **0.932** | **2.656** | **6.595** | **8.503** |
| `joint-4sfu-55-cca`（12V 高压） | `Always-LCM` | 0.639 | 2.326 | 146.662 | 161.175 | 23.835 |
| `joint-4sfu-55-cca`（12V 高压） | `Fixed-Threshold` | 0.489 | 1.268 | 20.107 | 37.210 | 20.730 |
| `joint-4sfu-55-cca`（12V 高压） | **`CA-SDPS`** | **0.490** | **1.255** | **19.025** | **37.723** | **20.733** |

---

## 4. 数据与图表索引

- **数据表（`csv/`）**：
  - [joint-ac-tcont-summary.csv](csv/joint-ac-tcont-summary.csv)：6 个双向联合场景 × 5 种策略 × 3 个方向（`BOTH / DL / UL`）× 4 类业务（`VO/VI/BE/BK` 对应 `T-CONT 1–4`）共 360 行均值、95% CI、P95/P99 及无线/光侧分段时延汇总。
  - [joint-ac-tcont-seeds.csv](csv/joint-ac-tcont-seeds.csv)：3,600 条逐种子分类统计原始对账记录。
  - [ca-sdps-summary.csv](csv/ca-sdps-summary.csv)、[ca-sdps-paired.csv](csv/ca-sdps-paired.csv)、[ca-sdps-seeds.csv](csv/ca-sdps-seeds.csv)、[experiment-manifest.json](csv/experiment-manifest.json)：实验四全套 400 次运行能耗、吞吐与总体配对数据。
- **图表（`figure/`，320 DPI PNG）**：
  - [06-joint-ac-tcont-delays.png](figure/06-joint-ac-tcont-delays.png)：四联图——(a) `4-SFU` 复合干扰四类业务时延、(b) `4-SFU` 强 CCA 干扰四类业务时延、(c) 上行无线 EDCA 段与光侧 `T-CONT 1–4` 段堆叠拆解、(d) 上下行分向时延对比。
  - [04-fttr-joint-and-sensitivity.png](figure/04-fttr-joint-and-sensitivity.png)：联合场景全网总能耗、有效吞吐与总体平均时延三指标对比图。

---

## 5. 一键复现命令

```powershell
$experiment = "results/261130实验1"
python -B tools/ca_sdps_run.py --suite 04-joint --phase formal --output $experiment
python -B tools/plot_ca_sdps.py --data $experiment
```
