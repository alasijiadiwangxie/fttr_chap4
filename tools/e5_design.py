"""Registered workloads, RF timelines and power profiles for the E5 Java experiments."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
from random import Random

from e2_design import BANDS, ECQ, FIXED, HCM, LCM, RF_DBM, RF_PERIOD_US, Case, arrivals, properties
from e3_experiments import E3
from e4_design import HYST
from pon_experiment_io import ROOT

FIXED_TUNED = "fixed-tuned"
MAIN = (LCM, HCM, FIXED, FIXED_TUNED, HYST, E3)
STATIC = (LCM, HCM)
PAPER, B3 = "paper", "B3"
DEVELOPMENT_SEEDS = (207491, 210031, 213077)
FORMAL_SEEDS = (223019, 227041, 233069, 239107, 244129, 250163, 257171, 263189, 269201, 277223)
FIXED_GRID = (15, 21, 26, 29, 31, 34, 38, 46, 54)
HYST_GRID = ((15, 27), (21, 33), (25, 29), (26, 36), (29, 33), (30, 32), (32, 42), (38, 48))
# The first sweep bracketed the observed crossings near 18–21 Mb/s. Refine all four RF bands there.
CROSS_LOADS = (5, 10, 15, 16, 17, 18, 19, 20, 21, 22, 23, 25, 27, 29, 31, 33, 35, 37, 40, 45, 50, 60, 70, 80, 90, 100)
DUTY_LOADS = (15, 45, 75)
DUTIES = (0, 10, 20, 35, 50)
INTENSITIES = ("weak", "medium", "strong")
INTERFERED_BANDS = ("primary", "secondary")
WINDOW_US = 500_000
DRAIN_GUARD_US = 650_000
RF_LEVELS = RF_DBM | {"medium": (-81, -84)}  # (interference at AP, interference at STA), dBm
CCA_DBM = -82
BASE_SINR_DB = 30
NOISE_DBM = -95


@dataclass(frozen=True)
class RfStage:
    start_us: int
    end_us: int
    band: str
    duty: int
    intensity: str


# The last pulse pattern crosses the observation boundary in the continuation arm.
JOINT_STAGES = (RfStage(75_000, 175_000, "secondary", 20, "medium"),
                RfStage(175_000, 275_000, "secondary", 35, "strong"),
                RfStage(275_000, 385_000, "primary", 35, "strong"),
                RfStage(450_000, WINDOW_US, "secondary", 35, "strong"))


@dataclass(frozen=True)
class Scenario:
    case: Case
    policies: tuple[str, ...] = MAIN
    rf_stages: tuple[RfStage, ...] = ()
    load_stages: tuple[tuple[int, int, int], ...] = ()
    continue_rf: bool = False
    reference: str = ""

    @property
    def drain_limit_us(self):
        return self.case.window_us + DRAIN_GUARD_US

    @property
    def rf_stop_us(self):
        return self.drain_limit_us if self.continue_rf else self.case.window_us


def static_radio(case):
    return (RfStage(0, case.window_us, case.rf, case.duty, case.intensity),) if case.duty else ()


def cross_case(band, load):
    duty = 35 if band != "clear" else 0
    case = Case("01-crossover", f"cross-{band}-{load:03d}", load, stas_per_sfu=1, pure_be=True,
                traffic_key=f"e5-cross-{load}", rf=band, duty=duty, power=PAPER)
    return Scenario(case, STATIC, static_radio(case))


def duty_case(band, load, duty):
    label = band if duty else "clear"
    case = Case("02-duty", f"duty-{label}-{load:03d}-{duty:02d}", load, rf=label, duty=duty,
                traffic_key=f"e5-mixed-{load}", power=PAPER)
    return Scenario(case, rf_stages=static_radio(case))


def intensity_case(band, level):
    case = duty_case(band, 45, 20)
    if level == "strong":
        return case  # The strong control is the exact same Java cohort as duty 20%.
    changed = replace(case.case, group="03-intensity", name=f"intensity-{band}-{level}", intensity=level)
    return replace(case, case=changed, rf_stages=static_radio(changed))


def continued(scenario):
    renamed = replace(scenario.case, name=scenario.case.name + "-continued", traffic_key=scenario.case.workload_key)
    return replace(scenario, case=renamed, continue_rf=True, reference=scenario.case.name)


def sensitivity(scenario):
    renamed = replace(scenario.case, group="05-sensitivity", name=f"b3-{scenario.case.name}", power=B3,
                      traffic_key=scenario.case.workload_key)
    return replace(scenario, case=renamed, reference=scenario.case.name)


def formal():
    for band in BANDS:
        for load in CROSS_LOADS:
            yield cross_case(band, load)
    for load in DUTY_LOADS:
        yield duty_case("clear", load, 0)
        for band in INTERFERED_BANDS:
            for duty in DUTIES[1:]:
                yield duty_case(band, load, duty)
    for band in INTERFERED_BANDS:
        for level in INTENSITIES[:-1]:
            yield intensity_case(band, level)
        yield continued(duty_case(band, 45, 35))
    for sfus in (2, 4):
        case = Case("04-joint", f"joint-{sfus}sfu", 55, sfus=sfus, uplink_share=.30, rf="dynamic", power=PAPER)
        joint = Scenario(case, rf_stages=JOINT_STAGES)
        yield joint
        yield continued(joint)
    for load in (25, 31, 37):
        yield sensitivity(cross_case("clear", load))
    for comparable in (duty_case("primary", 75, 35), duty_case("secondary", 45, 20), continued(joint)):
        yield sensitivity(comparable)


def training():
    candidates = tuple(FIXED if x == 31 else f"fixed-{x}" for x in FIXED_GRID)
    policies = (*candidates, *(f"{HYST}-{lo}-{hi}" for lo, hi in HYST_GRID))
    for name, rates, rf in (
        ("calib-clear-step", (9, 62, 21, 38, 12, 0), ("clear", 0, "weak")),
        ("calib-primary-wave", (25, 38, 27, 42, 25, 35), ("primary", 16, "weak")),
        ("calib-secondary-bursts", (11, 57, 9, 43, 14, 45), ("secondary", 26, "medium")),
    ):
        loads = tuple((i * 60_000, (i + 1) * 60_000, rate) for i, rate in enumerate(rates))
        band, duty, intensity = rf
        case = Case("calibration", name, max(rates), window_us=360_000, rf=band, duty=duty,
                    intensity=intensity, power=PAPER)
        yield Scenario(case, policies, static_radio(case), loads)


def packet_fixture(scenario, seed):
    if not scenario.load_stages:
        return arrivals(scenario.case, seed)
    packets = []
    for i, (start, end, rate) in enumerate(scenario.load_stages):
        stage = replace(scenario.case, per_ap_mbps=rate, window_us=end - start,
                        traffic_key=f"{scenario.case.workload_key}-{i}")
        packets.extend((start + time, *packet) for time, *packet in arrivals(stage, seed))
    return sorted(packets)


def interference(scenario, seed):
    """Maintain phase across a cut or continuation, across strengths, and across duty treatments."""
    for sfu in range(1, scenario.case.sfus + 1):
        phase = Random(f"E5-cca:{seed}:{sfu}").randrange(RF_PERIOD_US)
        for stage in scenario.rf_stages:
            period = RF_PERIOD_US
            width = period * stage.duty // 100
            end = scenario.rf_stop_us if stage.end_us == scenario.case.window_us else stage.end_us
            ap, sta = RF_LEVELS[stage.intensity]
            for pulse in range(stage.start_us + phase - period, end, period):
                start, stop = max(stage.start_us, pulse), min(end, pulse + width)
                if start < stop:
                    for sub in BANDS[stage.band]:
                        yield sfu, sub, start, stop, ap, sta


@lru_cache(maxsize=2)
def power_settings(profile):
    file = ROOT / "configs" / f"e5-{profile.lower()}-power.properties"
    return tuple(line.split("=", 1) for line in file.read_text(encoding="utf-8").splitlines()
                 if line and not line.startswith("#"))


def threshold_settings(policy, tuning):
    if policy == FIXED_TUNED:
        return FIXED, dict(threshold=tuning["fixed"])
    if policy.startswith("fixed-") and policy != FIXED:
        return FIXED, dict(threshold=int(policy.split("-")[1]))
    if policy == HYST:
        return HYST, dict(lower=tuning["lower"], upper=tuning["upper"])
    if policy.startswith(HYST + "-"):
        lower, upper = map(int, policy.split("-")[1:])
        return HYST, dict(lower=lower, upper=upper)
    return policy, dict(threshold=31) if policy == FIXED else {}


def scenario_settings(scenario, seed, fixture):
    case = scenario.case
    # Reuse the E2 packet, MAC, optics and clock settings. E5 supplies its own RF and power inputs.
    cfg = properties(replace(case, rf="clear", power=B3), seed, ECQ, fixture)
    stop = case.window_us
    ticks = range(5_000, stop, 5_000)
    cfg.update(power_settings(case.power))
    cfg.update({"fiber.uplink.poll.end.us": str(scenario.drain_limit_us if case.uplink_share else 250),
                "wifi.channel.observation.enabled": "true", "wifi.channel.passive.enabled": "true",
                "wifi.phy.per.enabled": "true", "wifi.phy.per.seed": str(seed),
                "wifi.phy.per.source": "SYNTHETIC_E5_RESEARCH",
                "wifi.phy.per.curves": "7,-12,1;7,10,0.5;7,30,0", "wifi.phy.per.frequency.model": "subchannel-blocks",
                "wifi.phy.per.reference.mpdu.bytes": "1530", "wifi.channel.interference.enabled": "true",
                "wifi.channel.interference.cca.threshold.dbm": str(CCA_DBM),
                "wifi.channel.interference.timeline": ";".join(",".join(map(str, pulse)) for pulse in interference(scenario, seed)),
                "wifi.channel.truth": ";".join(f"{sfu},{sta},{sub},0,{BASE_SINR_DB},-1,false,{NOISE_DBM}"
                                               for sta, sfu in enumerate(case.associations, 1) for sub in range(4)),
                "wifi.channel.feedback.airtime.us": "0",
                "wifi.channel.feedback": ";".join(f"{sfu},{sta},{sub},{tick-250},100,6000"
                                                  for tick in ticks for sta, sfu in enumerate(case.associations, 1)
                                                  for sub in range(4))})
    return cfg


def policy_overrides(scenario, policy, tuning):
    actual, thresholds = threshold_settings(policy, tuning)
    cfg = {"wifi.ap.control.policy": actual}
    if "threshold" in thresholds:
        cfg["wifi.ap.control.threshold.mbps"] = str(thresholds["threshold"])
    if "lower" in thresholds:
        cfg["wifi.ap.control.hysteresis.lower.mbps"] = str(thresholds["lower"])
        cfg["wifi.ap.control.hysteresis.upper.mbps"] = str(thresholds["upper"])
    if actual == E3:
        cfg["wifi.channel.scan.power.w"] = "0.5"
        cfg["wifi.channel.scan.schedule"] = ";".join(f"{sfu},{sub},{tick-1900+(sub-1)*430},400,6000"
                                                     for tick in range(5000, scenario.case.window_us, 5000)
                                                     for sfu in range(1, scenario.case.sfus + 1) for sub in (1, 2, 3))
    return cfg
