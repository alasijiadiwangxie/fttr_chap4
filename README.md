# CA-SDPS

`ca-sdps` 研究信道干扰下的 FTTR AP 节能。AP 根据可观测的信道和队列估计两档服务能力，用同一批业务的完整能耗和切换回本条件选择 LCM 或 HCM。

使用 JDK 11+ 和 Maven。`mvn package` 构建仿真器，`python -B tools/verify_ca_sdps_base.py` 运行底座短场景。

[基线与配置](results/benchmark/CA-SDPS底座与基线验收.md) · [最新实验报告与复现](results/ca-sdps/CA-SDPS信道干扰与节能评估.md) · [结果包](results/ca-sdps/)
