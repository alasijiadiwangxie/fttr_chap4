# CA-SDPS 开发底座验收

`ca-sdps` 从 `3ce93c2`（D1）签出。底座复用 FTTR、HE SU、EDCA、A-MPDU、干扰与误包、AP 能耗积分及帧交换结束后的安全切换。ECQ-SDPS 的算法和实验保存在 `ecq-sdps` 分支。

## 配置入口

| 功能 | 配置与来源 |
| --- | --- |
| 关闭控制或锁定两档 | `wifi.ap.control.policy=off`、`always-lcm` 或 `always-hcm` |
| 按流量切换 | `fixed-threshold` 默认 31 Mb/s。`hysteresis` 低于 21 Mb/s 降档、高于 33 Mb/s 升档，区间内和两个边界保持上次目标。可同时覆盖 `wifi.ap.control.hysteresis.lower.mbps` 和 `wifi.ap.control.hysteresis.upper.mbps`。双阈值取自 `4fa3148`。 |
| GIANT 授权恢复 | `fiber.uplink.dba.mode=giant-complete-recovery`，从 `b20968f` 移植。相关在途预算结算后重新判断有效需求，避免反复预约不足以装载整包的剩余额度。 |
| 只读 C3 预测 | 启用 `wifi.ap.observation.enabled=true`、`wifi.ap.prediction.enabled=true` 和 `wifi.ap.prediction.model=revised`。用 `wifi.ap.observation.period.us=5000` 和 `wifi.ap.prediction.window.us=5000` 设置采样周期和向前预测的时长。外部干扰启用且 `wifi.channel.passive.enabled=true` 时，`WIFI_AP_CCA_HISTORY` 记录主信道和宽带最近 5 ms 的忙时、覆盖、新鲜度与估计区间。忙时统计逻辑源自 `b20968f`。 |

按流量切换采用 5 ms 周期和 0.25 的 EWMA 权重。功率可通过六项配置覆盖，两个配置片段分别给出论文参考功率与 B3 初始研究功率，使用时把所选片段的参数合入场景配置。 [参考功率](../configs/e5-paper-power.properties) · [B3 功率](../configs/e5-b3-power.properties)

当前 C3 能比较两档的短窗服务预测。后续 CA-SDPS 预测将使用队列加 5 ms 预估到达作为共同需求，分别算容量、成功交付和未完成业务，再把排空能耗与切换开销算到同一结束时刻。本交付的切换策略仍由表中的基线规则决定。

## 实测核对

182 项 Maven 定向测试全部通过，覆盖光侧授权、帧交换、切换、报文守恒、能耗、CCA、A-MPDU、误包与只读预测。CCA 测试用 1 ms 的业务采样核对独立的 5 ms 忙时窗口，并检查次信道扫描只有完成后才进入 AP 的观测。9 项原 PON 场景的轨迹指纹及 B6 部分确认轨迹均与保留数据一致。

基线短场景使用 90 ms 的 10 → 50 → 10 Mb/s 阶梯，固定种子 101 和 1500 B 报文。各策略与 `682324a` 的同配置重放逐包匹配，切换时间与能耗也一致。不同策略之间的时序可以不同。

| 策略 | 唯一交付 | 切换次数 | AP 能耗（J） |
| --- | ---: | ---: | ---: |
| Always-LCM | 175 | 0 | 0.722576 |
| Always-HCM | 175 | 0 | 0.729151 |
| 31 Mb/s 单阈值 | 175 | 2 | 0.723036 |
| 21/33 Mb/s 双阈值 | 175 | 2 | 0.724475 |

双向短场景使用 2 台 SFU 和 4 台 STA。真实 HE SU、次信道干扰、A-MPDU 与 GIANT 恢复同时启用。8 个下行包和 10 个上行包各成功交付一次，49 笔光侧 DATA 预算的时隙和结算完成对账。两个下行聚合成员因次信道误包各重传一次。两台 AP 的 10 ms 活动时长分别守恒，合计能耗为 0.156275 J。此用例用人工 SINR–PER 曲线检查仿真机制。

## 保留数据与复现

- PON 基础模型和 EDCA 验收见 `main`。本分支保留本地 PON 回归基准、不可行 SLA 配置和 GIANT 恢复配置说明。 [PON 模型](https://github.com/alasijiadiwangxie/fttr_chap4/blob/main/docs/pon/PON_DBA_Model.md) · [PON 回归基准](../tools/fixtures/pon-smoke-summary.csv) · [不可行 SLA 配置](../configs/pon-infeasible-sla.properties)
- 实验一复用 E5 的 2,080 条全网静态样本。参考功率下，无干扰交点约 20.91 Mb/s，强次信道干扰场景约 17.63 Mb/s。完整 E5 表格和图表保存在 `ecq-sdps`。 [复现使用的参考样本](../tools/fixtures/e5-static-seeds.csv) · [原始 E5 静态数据](https://github.com/alasijiadiwangxie/fttr_chap4/blob/4b39466527945da53fb2f1fd53c939f5f9b2afb1/results/e5-interference/01-crossover/seeds.csv) · [CA-SDPS 最终实验](../results/ca-sdps/CA-SDPS信道干扰与节能评估.md)
- D1 及之前的阶段材料可在 `3ce93c2` 查阅，整理前的底座图表与完整 E5 副本可在 `b694e3c` 查阅。

在本仓库根目录运行，生成的配置和逐事件日志位于 `target/ca-sdps-base`。

```powershell
mvn -o '-Dtest=ApModeControlSimulationTest,ApModeSwitchSimulationTest,ApActivitySimulationTest,ApEnergySimulationTest,ApTrafficObservationSimulationTest,AmpduSimulationTest,ExternalCcaSimulationTest,SubchannelPerSimulationTest,CcaHistoryTest,ChannelManagementTest,ApAnalysisSimulationTest,ApServicePredictionTest,GiantRecoveryTest,GiantPipelinedLedgerTest,GiantCompletionTest' package
python -B tools/verify_ca_sdps_base.py
python -B tools/verify_pon_final.py
python -B tools/verify_b6_ampdu_trace.py --output target/b6-ampdu-verification
```

与 ECQ-SDPS 逐包对照时，先用 `682324a` 构建参考 JAR 并另存，再切回 `ca-sdps` 运行。

```powershell
python -B tools/verify_ca_sdps_base.py --reference-jar PATH_TO_REFERENCE_JAR
```
