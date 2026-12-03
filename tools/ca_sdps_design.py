"""CA-SDPS 研究方案（V2.1）四组核心递进实验的参数、流量与干扰时间线定义。"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from random import Random

# 策略标识常量
LCM = "always-lcm"
HCM = "always-hcm"
FIXED = "fixed-threshold"
HYST = "hysteresis"
CA_SDPS = "ca-sdps"
CA_NO_CHANNEL = "ca-no-channel"
CA_NO_CAPACITY = "ca-no-capacity"
CA_NO_RESIDENCY = "ca-no-residency"

STATIC_POLICIES = (LCM, HCM)
MAIN_POLICIES = (LCM, HCM, FIXED, HYST, CA_SDPS)
ABLATION_POLICIES = (LCM, HCM, FIXED, HYST, CA_SDPS, CA_NO_CHANNEL, CA_NO_CAPACITY, CA_NO_RESIDENCY)

# 独立标定种子与正式评估种子（严格隔离）
DEVELOPMENT_SEEDS = (207491, 210031, 213077)
FORMAL_SEEDS = (223019, 227041, 233069, 239107, 244129, 250163, 257171, 263189, 269201, 277223)

# 时间与信道常量
WINDOW_US = 500_000
DRAIN_GUARD_US = 650_000
RF_PERIOD_US = 4_000
CCA_DBM = -82
BASE_SINR_DB = 30
NOISE_DBM = -95

# 子信道频段映射（sub ∈ {0,1,2,3}）
BANDS: dict[str, tuple[int, ...]] = {
    "clear": (),
    "primary": (0,),
    "secondary": (3,),
    "secondary-per": (1, 2, 3),
    "wide": (0, 1, 2, 3),
}

# 外部干扰功率档位：(AP 侦听功率 dBm, STA 接收干扰功率 dBm)
# - weak/medium/strong 对标方案 §6.3(3) 三档标准参数
# - hidden-mod/hidden-strong 表征邻区隐藏节点/接收端次信道干扰（AP 侧 -90 dBm < -82 dBm 不触发 CCA，STA 侧遭受宽带子信道误包）
RF_LEVELS: dict[str, tuple[int, int]] = {
    "weak": (-85, -87),
    "medium": (-81, -84),
    "strong": (-74, -81),
    "hidden-mod": (-90, -75),
    "hidden-strong": (-90, -65),
}

# AP 射频分状态功耗参数：(idle_w, tx_w, rx_w)
POWERS: dict[str, dict[str, tuple[str, str, str]]] = {
    "paper": {
        "lcm": ("6.96", "12.96", "7.92"),
        "hcm": ("7.92", "15.00", "12.00"),
    },
    "B3": {
        "lcm": ("7.38", "9.20", "8.20"),
        "hcm": ("7.62", "10.50", "8.70"),
    },
}

# 四类宽带混合业务占比与包长：(AC, bytes, bit_share, qos_audit_deadline_us)
AC_MIX = (
    ("VO", 500, 0.07, 3_000),
    ("VI", 1_000, 0.12, 8_000),
    ("BE", 1_500, 0.74, 10_000),
    ("BK", 1_200, 0.07, 35_000),
)

# 标定冻结门限
FROZEN_FIXED_MBPS = 26
FROZEN_HYST_LOWER_MBPS = 20
FROZEN_HYST_UPPER_MBPS = 32

# 实验一补充次信道隐蔽误包静态扫描负载点（Mbps）
SEC_PER_CROSS_LOADS = (5, 10, 15, 18, 20, 22, 25, 28, 31, 34, 37, 40, 45, 50, 55, 60, 65, 70, 80, 90)

# 实验五：对标论文 Fig. 2(a) 的多包长静态扫描网格（周期 vs 泊松）与 BA/A-MPDU 敏感性配置
PAPER_PACKET_BYTES = (100, 300, 500, 700, 900, 1_100, 1_300, 1_500)
PAPER_INTERVAL_US = (90, 160, 230, 300, 375, 450, 525, 600)
PAPER_VARIANTS = (
    # (variant_key, arrival_mode, ack_rate_mbps, ampdu_max_mpdus, ampdu_max_bytes)
    ("ba24-mpdu8", "periodic", 24, 8, 65_535),
    ("ba24-mpdu8-poisson", "poisson", 24, 8, 65_535),
    ("ba24-agg64", "periodic", 24, 64, 65_535),
    ("ba6-mpdu8", "periodic", 6, 8, 65_535),
    ("ba6-agg64", "periodic", 6, 64, 65_535),
)


@dataclass(frozen=True)
class RfStage:
    start_us: int
    end_us: int
    band: str
    duty: int
    intensity: str


@dataclass(frozen=True)
class Scenario:
    suite: str
    name: str
    per_ap_mbps: int | float
    window_us: int = WINDOW_US
    sfus: int = 1
    stas_per_sfu: int = 2
    uplink_share: float = 0.0
    pure_be: bool = False
    traffic: str = "constant"
    traffic_key: str = ""
    rf: str = "clear"
    duty: int = 0
    intensity: str = "strong"
    power: str = "paper"
    policies: tuple[str, ...] = MAIN_POLICIES
    rf_stages: tuple[RfStage, ...] = ()
    load_stages: tuple[tuple[int, int, int], ...] = ()
    arrival_mode: str = "poisson"
    packet_bytes: int = 1_500
    interval_us: int = 0
    ack_rate_mbps: int = 24
    ampdu_enabled: bool = True
    ampdu_max_mpdus: int = 8
    ampdu_max_bytes: int = 65_535
    config_variant: str = "ba24-mpdu8"
    drain_guard_us: int = DRAIN_GUARD_US
    collect_timeline: bool = False

    @property
    def associations(self) -> tuple[int, ...]:
        return tuple(sfu for sfu in range(1, self.sfus + 1) for _ in range(self.stas_per_sfu))

    @property
    def workload_key(self) -> str:
        return self.traffic_key or self.name

    @property
    def drain_limit_us(self) -> int:
        return self.window_us + self.drain_guard_us


# 实验四：方案 §6.4 五阶段时变无线干扰（次中 -> 次强 -> 主强 -> 无干扰 -> 次强）
JOINT_CCA_STAGES = (
    RfStage(0, 100_000, "secondary", 20, "medium"),
    RfStage(100_000, 200_000, "secondary", 35, "strong"),
    RfStage(200_000, 300_000, "primary", 35, "strong"),
    RfStage(400_000, WINDOW_US, "secondary", 35, "strong"),
)

# 实验四补充：包含次信道 CCA 与隐蔽次信道误包的五阶段复合家庭环境
JOINT_MIXED_STAGES = (
    RfStage(0, 100_000, "secondary", 35, "strong"),
    RfStage(100_000, 220_000, "secondary-per", 100, "hidden-strong"),
    RfStage(220_000, 320_000, "primary", 35, "strong"),
    RfStage(400_000, WINDOW_US, "secondary-per", 100, "hidden-mod"),
)


def static_rf(rf: str, duty: int, intensity: str, window_us: int = WINDOW_US) -> tuple[RfStage, ...]:
    if rf == "clear" or duty <= 0:
        return ()
    return (RfStage(0, window_us, rf, duty, intensity),)


def build_scenarios(selected_suite: str = "all") -> list[Scenario]:
    """构造四组递进实验的全部场景列表。"""
    scenarios: list[Scenario] = []

    # 1. 与论文交点主配置一致：逐包长泊松扫描，五类干扰统一使用同一网格。
    if selected_suite in ("all", "01-crossover"):
        for band in ("clear", "primary", "wide", "secondary", "secondary-per"):
            duty = 0 if band == "clear" else 100 if band == "secondary-per" else 35
            intensity = "hidden-mod" if band == "secondary-per" else "strong"
            for pkt_bytes in PAPER_PACKET_BYTES:
                for ipi_us in PAPER_INTERVAL_US:
                    scenarios.append(Scenario(
                        suite="01-crossover",
                        name=f"cross-{band}-b{pkt_bytes:04d}-i{ipi_us:03d}",
                        per_ap_mbps=round(pkt_bytes * 8.0 / ipi_us, 6),
                        stas_per_sfu=1,
                        pure_be=True,
                        traffic_key=f"paper-poisson-b{pkt_bytes:04d}-i{ipi_us:03d}",
                        rf=band,
                        duty=duty,
                        intensity=intensity,
                        power="paper",
                        policies=STATIC_POLICIES,
                        rf_stages=static_rf(band, duty, intensity),
                        packet_bytes=pkt_bytes,
                        interval_us=ipi_us,
                    ))

    # 2. 实验二：不同干扰频段、占空比、强度及隐蔽次信道误包下的在线对比
    if selected_suite in ("all", "02-interference"):
        for load in (15, 24, 45, 75):
            tkey = f"ca-mixed-{load}"
            scenarios.append(Scenario(
                suite="02-interference",
                name=f"duty-clear-{load:03d}-00",
                per_ap_mbps=load,
                traffic_key=tkey,
                rf="clear",
                duty=0,
                intensity="strong",
                rf_stages=(),
            ))
            for band in ("primary", "secondary"):
                for duty in (10, 20, 35, 50):
                    scenarios.append(Scenario(
                        suite="02-interference",
                        name=f"duty-{band}-{load:03d}-{duty:02d}",
                        per_ap_mbps=load,
                        traffic_key=tkey,
                        rf=band,
                        duty=duty,
                        intensity="strong",
                        rf_stages=static_rf(band, duty, "strong"),
                    ))

        # 45 Mbps, 20% 占空比下的弱 / 中强度对比（强干扰已在 duty-*-045-20 中覆盖）
        for band in ("primary", "secondary"):
            for level in ("weak", "medium"):
                scenarios.append(Scenario(
                    suite="02-interference",
                    name=f"intensity-{band}-045-20-{level}",
                    per_ap_mbps=45,
                    traffic_key="ca-mixed-45",
                    rf=band,
                    duty=20,
                    intensity=level,
                    rf_stages=static_rf(band, 20, level),
                ))

        # 次信道接收端隐蔽误包（AP 侧无 CCA 忙、STA 侧次信道低 SINR）：检验固定门限盲目升档导致的重传耗能
        for load in (24, 38, 45):
            tkey = f"ca-mixed-{load}"
            for tag, level in (("mod", "hidden-mod"), ("strong", "hidden-strong")):
                scenarios.append(Scenario(
                    suite="02-interference",
                    name=f"hidden-sec-per-{load:03d}-{tag}",
                    per_ap_mbps=load,
                    traffic_key=tkey,
                    rf="secondary-per",
                    duty=100,
                    intensity=level,
                    rf_stages=static_rf("secondary-per", 100, level),
                ))

    # 3. 实验三：动态波动流量与三模块正交消融实验（ca.channel / ca.capacity / ca.residency）
    if selected_suite in ("all", "03-ablation"):
        # 3A. 方案 §6.4 跨越交叉点的阶梯波动流（10-60-15-50-24 Mbps）+ 次信道强 CCA 干扰
        step_cca = tuple((i * 100_000, (i + 1) * 100_000, r) for i, r in enumerate((10, 60, 15, 50, 24)))
        scenarios.append(Scenario(
            suite="03-ablation",
            name="dyn-step-sec-cca",
            per_ap_mbps=60,
            traffic="step",
            traffic_key="ca-dyn-step-cca",
            rf="secondary",
            duty=35,
            intensity="strong",
            policies=ABLATION_POLICIES,
            rf_stages=static_rf("secondary", 35, "strong"),
            load_stages=step_cca,
        ))

        # 3B. 阶梯波动流（12-45-15-38-12 Mbps）+ 次信道隐蔽强误包（重点检验 ca.channel）
        step_per = tuple((i * 100_000, (i + 1) * 100_000, r) for i, r in enumerate((12, 45, 15, 38, 12)))
        scenarios.append(Scenario(
            suite="03-ablation",
            name="dyn-step-sec-per",
            per_ap_mbps=45,
            traffic="step",
            traffic_key="ca-dyn-step-per",
            rf="secondary-per",
            duty=100,
            intensity="hidden-strong",
            policies=ABLATION_POLICIES,
            rf_stages=static_rf("secondary-per", 100, "hidden-strong"),
            load_stages=step_per,
        ))

        # 3C. 主信道强干扰过载阶梯流（15-58-24-54-15 Mbps，主信道 35% 下 LCM 饱和约 40 Mbps，检验 ca.capacity 与交叉点左移）
        step_pri = tuple((i * 100_000, (i + 1) * 100_000, r) for i, r in enumerate((15, 58, 24, 54, 15)))
        scenarios.append(Scenario(
            suite="03-ablation",
            name="dyn-overload-pri-cca",
            per_ap_mbps=58,
            traffic="step",
            traffic_key="ca-dyn-overload-pri",
            rf="primary",
            duty=35,
            intensity="strong",
            policies=ABLATION_POLICIES,
            rf_stages=static_rf("primary", 35, "strong"),
            load_stages=step_pri,
        ))

        # 3D. 交叉点边缘高频振荡突发流（每 10 ms 在 15 与 21 Mbps 间快速切换，检验 ca.residency 防乒乓能力）
        jitter_stages = tuple((t, min(WINDOW_US, t + 10_000), 15 if (t // 10_000) % 2 == 0 else 21)
                              for t in range(0, WINDOW_US, 10_000))
        scenarios.append(Scenario(
            suite="03-ablation",
            name="dyn-jitter-crossover",
            per_ap_mbps=21,
            traffic="jitter",
            traffic_key="ca-dyn-jitter",
            rf="secondary",
            duty=35,
            intensity="strong",
            policies=ABLATION_POLICIES,
            rf_stages=static_rf("secondary", 35, "strong"),
            load_stages=jitter_stages,
        ))

    # 4. 实验四：多 SFU FTTR 光无线联合验证（70% DL + 30% UL + GIANT DBA）与 B3 功率参数敏感性
    if selected_suite in ("all", "04-joint"):
        for sfus in (2, 4):
            scenarios.append(Scenario(
                suite="04-joint",
                name=f"joint-{sfus}sfu-55-cca",
                per_ap_mbps=55,
                sfus=sfus,
                stas_per_sfu=2,
                uplink_share=0.30,
                traffic_key=f"ca-joint-{sfus}sfu-55",
                rf="dynamic-cca",
                duty=35,
                intensity="strong",
                power="paper",
                rf_stages=JOINT_CCA_STAGES,
            ))
            scenarios.append(Scenario(
                suite="04-joint",
                name=f"joint-{sfus}sfu-38-mixed",
                per_ap_mbps=38,
                sfus=sfus,
                stas_per_sfu=2,
                uplink_share=0.30,
                traffic_key=f"ca-joint-{sfus}sfu-38",
                rf="dynamic-mixed",
                duty=35,
                intensity="strong",
                power="paper",
                rf_stages=JOINT_MIXED_STAGES,
            ))

        # 功率参数敏感性对照（B3 功率组，复用完全相同的业务与干扰输入）
        b3_targets = (
            Scenario(
                suite="04-joint",
                name="b3-duty-sec-024-35",
                per_ap_mbps=24,
                traffic_key="ca-mixed-24",
                rf="secondary",
                duty=35,
                intensity="strong",
                power="B3",
                rf_stages=static_rf("secondary", 35, "strong"),
            ),
            Scenario(
                suite="04-joint",
                name="b3-hidden-sec-per-038-strong",
                per_ap_mbps=38,
                traffic_key="ca-mixed-38",
                rf="secondary-per",
                duty=100,
                intensity="hidden-strong",
                power="B3",
                rf_stages=static_rf("secondary-per", 100, "hidden-strong"),
            ),
            Scenario(
                suite="04-joint",
                name="b3-joint-2sfu-55-cca",
                per_ap_mbps=55,
                sfus=2,
                stas_per_sfu=2,
                uplink_share=0.30,
                traffic_key="ca-joint-2sfu-55",
                rf="dynamic-cca",
                duty=35,
                intensity="strong",
                power="B3",
                rf_stages=JOINT_CCA_STAGES,
            ),
            Scenario(
                suite="04-joint",
                name="b3-joint-2sfu-38-mixed",
                per_ap_mbps=38,
                sfus=2,
                stas_per_sfu=2,
                uplink_share=0.30,
                traffic_key="ca-joint-2sfu-38",
                rf="dynamic-mixed",
                duty=35,
                intensity="strong",
                power="B3",
                rf_stages=JOINT_MIXED_STAGES,
            ),
        )
        scenarios.extend(b3_targets)

    # 5. 实验五（独立套件）：对标论文 Fig. 2(a) 的固定间隔 × 多包长静态交叉与 BA/A-MPDU 敏感性复现
    if selected_suite == "05-paper-crossover":
        for check_load in SEC_PER_CROSS_LOADS:
            scenarios.append(Scenario(
                suite="05-paper-e5-audit",
                name=f"audit-e5-clear-{check_load:03d}",
                per_ap_mbps=check_load,
                stas_per_sfu=1,
                pure_be=True,
                traffic_key=f"e5-cross-{check_load}",
                rf="clear",
                duty=0,
                intensity="strong",
                power="paper",
                policies=STATIC_POLICIES,
            ))
        for variant_key, arr_mode, ack_rate, max_mpdus, max_bytes in PAPER_VARIANTS:
            for pkt_bytes in PAPER_PACKET_BYTES:
                for ipi_us in PAPER_INTERVAL_US:
                    tkey = (
                        f"paper-b{pkt_bytes:04d}-i{ipi_us:03d}"
                        if arr_mode == "periodic"
                        else f"paper-poisson-b{pkt_bytes:04d}-i{ipi_us:03d}"
                    )
                    scenarios.append(Scenario(
                        suite="05-paper-crossover",
                        name=f"paper-{variant_key}-b{pkt_bytes:04d}-i{ipi_us:03d}",
                        per_ap_mbps=round(pkt_bytes * 8.0 / ipi_us, 6),
                        stas_per_sfu=1,
                        pure_be=True,
                        traffic=arr_mode,
                        traffic_key=tkey,
                        rf="clear",
                        duty=0,
                        intensity="strong",
                        power="paper",
                        policies=STATIC_POLICIES,
                        arrival_mode=arr_mode,
                        packet_bytes=pkt_bytes,
                        interval_us=ipi_us,
                        ack_rate_mbps=ack_rate,
                        ampdu_max_mpdus=max_mpdus,
                        ampdu_max_bytes=max_bytes,
                        config_variant=variant_key,
                    ))

    return scenarios


def _generate_stage_arrivals(workload_key: str, sfus: int, stas_per_sfu: int, uplink_share: float,
                             pure_be: bool, seed: int, stage_index: int, lo_us: int, hi_us: int,
                             per_ap_mbps: int | float, packet_bytes: int = 1_500,
                             mean_interval_us: int = 0) -> list[tuple[int, str, int, str, int]]:
    """按固定随机种子生成分段泊松到达序列（微秒时间戳，确保所有策略输入逐包完全一致）。"""
    directions = (("DL", 1.0 - uplink_share), ("UL", uplink_share))
    ac_profile = (("BE", packet_bytes, 1.0, 10_000),) if pure_be else AC_MIX
    total_stas = sfus * stas_per_sfu
    packets: list[tuple[int, str, int, str, int]] = []
    for direction, dir_share in directions:
        if dir_share <= 0:
            continue
        devices = sfus if direction == "DL" else total_stas
        for device in range(1, devices + 1):
            for ac, size, ac_share, _ in ac_profile:
                rate_mbps = per_ap_mbps * sfus * dir_share * ac_share / devices
                if rate_mbps <= 0:
                    continue
                lambd = (1.0 / mean_interval_us) if (pure_be and mean_interval_us > 0 and devices == 1 and dir_share == 1.0) else (rate_mbps / (size * 8))
                rng = Random(f"E2-data:{workload_key}:{seed}:{stage_index}:{direction}:{device}:{ac}")
                now = lo_us + rng.expovariate(lambd)
                while now < hi_us:
                    first_sta = (device - 1) * stas_per_sfu + 1
                    sta = rng.randrange(first_sta, first_sta + stas_per_sfu) if direction == "DL" else device
                    packets.append((int(now), direction, sta, ac, size))
                    now += rng.expovariate(lambd)
    return packets


def packet_fixture(scenario: Scenario, seed: int) -> list[tuple[int, str, int, str, int]]:
    """生成整个观察窗的逐包输入序列。"""
    if scenario.arrival_mode == "periodic":
        if scenario.sfus != 1 or scenario.stas_per_sfu != 1 or scenario.uplink_share != 0.0 or not scenario.pure_be:
            raise ValueError(f"{scenario.name}: periodic fixture requires single-AP single-STA pure BE DL")
        if scenario.interval_us <= 0:
            raise ValueError(f"{scenario.name}: periodic fixture requires positive interval_us")
        return [(t, "DL", 1, "BE", scenario.packet_bytes) for t in range(0, scenario.window_us, scenario.interval_us)]
    if not scenario.load_stages:
        return sorted(_generate_stage_arrivals(
            scenario.workload_key, scenario.sfus, scenario.stas_per_sfu, scenario.uplink_share,
            scenario.pure_be, seed, 0, 0, scenario.window_us, scenario.per_ap_mbps,
            scenario.packet_bytes, scenario.interval_us,
        ))
    packets: list[tuple[int, str, int, str, int]] = []
    for idx, (lo_us, hi_us, rate_mbps) in enumerate(scenario.load_stages):
        packets.extend(_generate_stage_arrivals(
            f"{scenario.workload_key}-{idx}", scenario.sfus, scenario.stas_per_sfu, scenario.uplink_share,
            scenario.pure_be, seed, 0, 0, hi_us - lo_us, rate_mbps,
        ))
        # 平移分段起点至全局时间戳
        offset = len(packets)
    # 逐段带偏移重排确保与分阶段独立采样等价
    packets.clear()
    for idx, (lo_us, hi_us, rate_mbps) in enumerate(scenario.load_stages):
        stage_pkts = _generate_stage_arrivals(
            f"{scenario.workload_key}-{idx}", scenario.sfus, scenario.stas_per_sfu, scenario.uplink_share,
            scenario.pure_be, seed, 0, 0, hi_us - lo_us, rate_mbps,
        )
        packets.extend((lo_us + t, d, sta, ac, sz) for t, d, sta, ac, sz in stage_pkts)
    return sorted(packets)


def interference_pulses(scenario: Scenario, seed: int) -> list[tuple[int, int, int, int, int, int]]:
    """按随机初始相位生成固定 4 ms 周期（或 100% 连续）外部干扰脉冲序列。"""
    pulses: list[tuple[int, int, int, int, int, int]] = []
    for sfu in range(1, scenario.sfus + 1):
        phase = Random(f"E5-cca:{seed}:{sfu}").randrange(RF_PERIOD_US)
        for stage in scenario.rf_stages:
            # 只停止新业务；最后一个干扰阶段延续到有限排空保护时刻。
            stage_end = scenario.drain_limit_us if stage.end_us == scenario.window_us else stage.end_us
            bands = BANDS[stage.band]
            if not bands or stage.duty <= 0:
                continue
            ap_dbm, sta_dbm = RF_LEVELS[stage.intensity]
            if stage.duty >= 100:
                for sub in bands:
                    pulses.append((sfu, sub, stage.start_us, stage_end, ap_dbm, sta_dbm))
                continue
            width = RF_PERIOD_US * stage.duty // 100
            for p_start in range(stage.start_us + phase - RF_PERIOD_US, stage_end, RF_PERIOD_US):
                start, stop = max(stage.start_us, p_start), min(stage_end, p_start + width)
                if start < stop:
                    for sub in bands:
                        pulses.append((sfu, sub, start, stop, ap_dbm, sta_dbm))
    return pulses


def build_properties(scenario: Scenario, seed: int, policy: str,
                     packets: list[tuple[int, str, int, str, int]],
                     pulses: list[tuple[int, int, int, int, int, int]]) -> dict[str, str]:
    """生成可直接传给 Java ConfigLoader 的完整 .properties 键值字典。"""
    actual_policy = CA_SDPS if policy.startswith("ca-") else policy
    ba_symbols = math.ceil((16 + 32 * 8 + 6) / (scenario.ack_rate_mbps * 4))
    ack_timeout_us = max(60, 16 + (20 + 4 * ba_symbols) + 9)
    settings: dict[str, str] = {
        "sfu.count": str(scenario.sfus),
        "sta.count": str(len(scenario.associations)),
        "traffic.mode": "manual",
        "traffic.direction": "BOTH" if scenario.uplink_share > 0 else "DL",
        "packet.bytes": str(scenario.packet_bytes),
        # 光侧：10G 共享下行 + 2.5G 分帧上行 + GIANT 完整恢复 DBA
        "fiber.downlink.mode": "pon-shared",
        "fiber.downlink.rate.mbps": "10000",
        "fiber.downlink.propagation.us": "10",
        "fiber.uplink.mode": "pon-framed",
        "fiber.uplink.rate.mbps": "2500",
        "fiber.uplink.propagation.us": "10.025",
        "fiber.uplink.frame.period.us": "125",
        "fiber.uplink.report.enabled": "true",
        "fiber.uplink.bwmap.enabled": "true",
        "fiber.uplink.demand.ledger.enabled": "true",
        "fiber.uplink.poll.enabled": "true",
        "fiber.uplink.poll.bytes": "64",
        "fiber.uplink.poll.interval.frames": "1",
        "fiber.uplink.poll.end.us": str(scenario.drain_limit_us if scenario.uplink_share > 0 else 250),
        "fiber.uplink.dba.mode": "giant-complete-recovery",
        "fiber.uplink.tcont.enabled": "true",
        # 无线侧：802.11ax HE SU + EDCA + A-MPDU
        "wifi.model": "he-su",
        "wifi.mac.exchange": "data-sifs-ack",
        "wifi.mac.access": "edca-multi-ac",
        "wifi.mac.sifs.us": "16",
        "wifi.mac.slot.us": "9",
        "wifi.mac.ack.rate.mbps": str(scenario.ack_rate_mbps),
        "wifi.mac.ack.timeout.us": str(ack_timeout_us),
        "wifi.mac.retry.max": "2",
        "wifi.mac.edca.seed": str(seed),
        "wifi.mac.edca.BE.aifsn": "3",
        "wifi.mac.ampdu.enabled": str(scenario.ampdu_enabled).lower(),
        "wifi.mac.ampdu.max-mpdus": str(scenario.ampdu_max_mpdus),
        # 状态统计、能耗与模式切换硬件开销
        "wifi.ap.activity.enabled": "true",
        "wifi.ap.activity.window.us": str(scenario.window_us),
        "wifi.ap.control.end.us": str(scenario.drain_limit_us),
        "wifi.ap.energy.enabled": "true",
        "wifi.ap.observation.enabled": "true",
        "wifi.ap.qos.enabled": "true",
        "wifi.ap.switch.enabled": "true",
        "wifi.ap.switch.lcm-to-hcm.delay.us": "40.125",
        "wifi.ap.switch.lcm-to-hcm.power.w": "11.50",
        "wifi.ap.switch.hcm-to-lcm.delay.us": "25.250",
        "wifi.ap.switch.hcm-to-lcm.power.w": "8.75",
        # 控制周期与平滑系数
        "wifi.ap.control.policy": actual_policy,
        "wifi.ap.control.period.us": "5000",
        "wifi.ap.control.ewma.alpha": "0.25",
    }

    if scenario.ampdu_max_bytes != 65_535:
        settings["wifi.mac.ampdu.max-bytes"] = str(scenario.ampdu_max_bytes)

    for sta_id, sfu_id in enumerate(scenario.associations, 1):
        settings[f"sta.{sta_id}.sfu.id"] = str(sfu_id)

    for ac, _, _, deadline_us in AC_MIX:
        settings[f"wifi.ap.qos.{ac}.deadline.us"] = str(deadline_us)

    # 每台 SFU 配置 4 类 T-CONT 契约
    alloc_ids: list[str] = []
    tcont_specs = (
        (1, "VO", {"si.fixed.frames": 1, "ab.fixed.bytes": 1200}),
        (2, "VI", {"si.max.frames": 1, "ab.min.bytes": 2400}),
        (3, "BE", {"si.max.frames": 2, "ab.min.bytes": 2400, "si.min.frames": 1, "ab.sur.bytes": 2400}),
        (4, "BK", {"si.max.frames": 1, "ab.min.bytes": 0, "si.min.frames": 1, "ab.sur.bytes": 12000}),
    )
    for sfu_id in range(1, scenario.sfus + 1):
        for kind, ac, params in tcont_specs:
            alloc = sfu_id * 100 + kind
            alloc_ids.append(str(alloc))
            prefix = f"fiber.uplink.tcont.alloc.{alloc}."
            settings[prefix + "sfu.id"] = str(sfu_id)
            settings[prefix + "type"] = str(kind)
            settings[prefix + "classes"] = ac
            for k, v in params.items():
                settings[prefix + k] = str(v)
    settings["fiber.uplink.tcont.alloc.ids"] = ",".join(alloc_ids)

    # 射频功率参数组（paper 12V 或 B3）
    for mode_key, (idle_w, tx_w, rx_w) in POWERS[scenario.power].items():
        settings[f"wifi.ap.energy.{mode_key}.idle.w"] = idle_w
        settings[f"wifi.ap.energy.{mode_key}.tx.w"] = tx_w
        settings[f"wifi.ap.energy.{mode_key}.rx.w"] = rx_w

    # 无线信道真值、干扰时间线与 STA 子信道反馈报告
    ticks = range(5_000, scenario.drain_limit_us, 5_000)
    settings.update({
        "wifi.channel.observation.enabled": "true",
        "wifi.channel.passive.enabled": "true",
        "wifi.phy.per.enabled": "true",
        "wifi.phy.per.seed": str(seed),
        "wifi.phy.per.source": "SYNTHETIC_CA_SDPS",
        "wifi.phy.per.curves": "7,-12,1;7,10,0.5;7,30,0",
        "wifi.phy.per.frequency.model": "subchannel-blocks",
        "wifi.phy.per.reference.mpdu.bytes": "1530",
        "wifi.channel.interference.enabled": "true",
        "wifi.channel.interference.cca.threshold.dbm": str(CCA_DBM),
        "wifi.channel.interference.timeline": ";".join(",".join(map(str, p)) for p in pulses),
        "wifi.channel.truth": ";".join(
            f"{sfu},{sta},{sub},0,{BASE_SINR_DB},-1,false,{NOISE_DBM}"
            for sta, sfu in enumerate(scenario.associations, 1) for sub in range(4)
        ),
        "wifi.channel.feedback.airtime.us": "0",
        "wifi.channel.feedback": ";".join(
            f"{sfu},{sta},{sub},{tick - 250},100,6000"
            for tick in ticks for sta, sfu in enumerate(scenario.associations, 1) for sub in range(4)
        ),
    })

    # 策略专属参数与辅助信道扫描开销
    if policy == FIXED:
        settings["wifi.ap.control.threshold.mbps"] = str(FROZEN_FIXED_MBPS)
    elif policy == HYST:
        settings["wifi.ap.control.hysteresis.lower.mbps"] = str(FROZEN_HYST_LOWER_MBPS)
        settings["wifi.ap.control.hysteresis.upper.mbps"] = str(FROZEN_HYST_UPPER_MBPS)
    elif actual_policy == CA_SDPS:
        settings["wifi.ap.control.residency.minimum.us"] = "500"
        settings["wifi.ap.control.residency.reverse.margin.uj"] = "25"
        settings["wifi.ap.control.ca.channel.enabled"] = "false" if policy == CA_NO_CHANNEL else "true"
        settings["wifi.ap.control.ca.capacity.enabled"] = "false" if policy == CA_NO_CAPACITY else "true"
        settings["wifi.ap.control.ca.residency.enabled"] = "false" if policy == CA_NO_RESIDENCY else "true"
        if policy != CA_NO_CHANNEL:
            settings["wifi.channel.scan.power.w"] = "0.5"
            settings["wifi.channel.scan.schedule"] = ";".join(
                f"{sfu},{sub},{tick - 1900 + (sub - 1) * 430},400,6000"
                for tick in ticks for sfu in range(1, scenario.sfus + 1) for sub in (1, 2, 3)
            )

    # 逐包手动注入配置
    if not packets:
        del settings["packet.bytes"]
        settings.update({
            "traffic.mode": "poisson",
            "traffic.duration.us": str(scenario.window_us),
            "traffic.sfu.1.rate.pps": "0",
        })
        return settings

    settings["packet.arrival.us"] = ",".join(str(p[0]) for p in packets)
    for pid, (_, direction, sta_id, ac, size) in enumerate(packets, 1):
        prefix = f"packet.{pid}."
        if scenario.uplink_share > 0:
            settings[prefix + "direction"] = direction
        if sta_id != 1:
            settings[prefix + "sta.id"] = str(sta_id)
        if ac != "BE":
            settings[prefix + "type"] = ac
        if size != scenario.packet_bytes:
            settings[prefix + "bytes"] = str(size)
    return settings
