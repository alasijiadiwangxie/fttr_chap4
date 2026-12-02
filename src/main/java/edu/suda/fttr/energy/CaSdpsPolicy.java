package edu.suda.fttr.energy;

import edu.suda.fttr.channel.AuxChannelScan;
import edu.suda.fttr.channel.CcaHistory;
import edu.suda.fttr.energy.ApModePredictor.CandidateForecast;
import edu.suda.fttr.energy.ApModePredictor.ServiceWork;
import edu.suda.fttr.entity.ApEnergyModel;
import edu.suda.fttr.entity.ApModeController;
import edu.suda.fttr.entity.ApModeController.CaOptions;
import edu.suda.fttr.entity.ApModeSwitch;
import edu.suda.fttr.entity.ApTrafficObserver.Observation;
import edu.suda.fttr.entity.Packet;
import edu.suda.fttr.phy.ApCapabilityMode;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.List;
import java.util.Objects;
import java.util.Optional;
import java.util.function.IntFunction;

/**
 * 面向 FTTR AP 的信道干扰感知半动态能力控制策略（CA-SDPS）。
 * 每周期执行三步决策：① 慢档容量饱和兜底；② 同等业务完整结算能耗对比；③ 往返切换回本与最小驻留防抖。
 */
public final class CaSdpsPolicy {
    private static final int REQUIRED_DEFICIT_WINDOWS = 2;
    private static final double MIN_SERVICE_GAIN_FRACTION = 0.10;
    private static final long SCAN_SMOOTH_WINDOW_NS = 20_000_000L;
    private static final double UNKNOWN_WIDE_EXPECTED = 0.25;
    private static final double UNKNOWN_WIDE_CONSERVATIVE = 0.50;
    private static final double EPSILON = 1e-9;

    public enum Reason {
        SWITCH_IN_PROGRESS,
        SAME_TICK_GUARD,
        TRANSITION_OUTSIDE_WINDOW,
        ALTERNATIVE_UNSERVICEABLE,
        CAPACITY_RECOVERY,
        KEEP_LOWER_COST,
        REVERSE_HYSTERESIS,
        PAYBACK_BEYOND_WINDOW,
        INSUFFICIENT_HEADROOM,
        CHANNEL_UNCERTAIN,
        CONSERVATIVE_LOSS,
        RESIDENCY_HOLD,
        ECONOMICAL_SWITCH;

        public boolean requestsChange() {
            return this == CAPACITY_RECOVERY || this == ECONOMICAL_SWITCH;
        }
    }

    private final ApEnergyModel energyModel;
    private final ApModeSwitch.Settings switching;
    private final long periodNs;
    private final double alpha;
    private final CaOptions options;
    private final double scanDutyPowerW;

    @SuppressWarnings("unchecked")
    private final Deque<ScanSample>[] secondaryScanHistory = new Deque[] {
            new ArrayDeque<>(), new ArrayDeque<>(), new ArrayDeque<>(), new ArrayDeque<>()
    };
    private final long[] lastScanMeasuredNs = new long[] {-1, -1, -1, -1};

    private ApCapabilityMode previousObservedMode;
    private int deficitWindows;
    private double previousDeliveredMbps;
    private double measuredServiceMbps;
    private double previousArrivalForecastMbps = Double.NaN;
    private double arrivalErrorMbps;

    private long residenceStartedNs;
    private long residenceEligibleAtNs;
    private boolean afterSwitch;
    private Reason pendingSwitchReason;
    private long pendingEconomicPaybackNs;

    public CaSdpsPolicy(ApEnergyModel energyModel, ApModeSwitch.Settings switching,
                        ApModeController.Settings controlSettings, ApCapabilityMode initialMode,
                        double scanDutyPowerW) {
        this.energyModel = Objects.requireNonNull(energyModel, "energyModel");
        this.switching = Objects.requireNonNull(switching, "switching");
        this.periodNs = controlSettings.periodNs();
        this.alpha = controlSettings.alpha();
        this.options = controlSettings.caOptions();
        this.scanDutyPowerW = options.channelEnabled() ? Math.max(0.0, scanDutyPowerW) : 0.0;
        this.previousObservedMode = initialMode;
        this.residenceStartedNs = 0L;
        this.residenceEligibleAtNs = 0L;
        this.afterSwitch = false;
    }

    /** 仅利用已完成的本地侦听与有效期内辅助扫描，通过 Fréchet 上下界合成主信道和宽带忙时估计。 */
    public WideOccupancy observeOccupancy(long nowNs, ApCapabilityMode currentMode, CcaHistory.Snapshot cca,
                                          IntFunction<Optional<AuxChannelScan.Result>> auxScanLookup) {
        if (!options.channelEnabled()) {
            return new WideOccupancy(0.0, 0.0, 0.0, 0.0, false);
        }
        double primary = cca == null ? 0.0 : cca.primary.lower();
        if (currentMode == ApCapabilityMode.HCM && cca != null && !cca.wide.incomplete()) {
            double wide = cca.wide.lower();
            return new WideOccupancy(primary, wide, wide, wide, false);
        }
        boolean allBandsFresh = true;
        double[] secBusy = new double[4];
        for (int sub = 1; sub <= 3; sub++) {
            Optional<AuxChannelScan.Result> latest = auxScanLookup == null ? Optional.empty() : auxScanLookup.apply(sub);
            Deque<ScanSample> ring = secondaryScanHistory[sub];
            long cutoff = Math.max(0L, nowNs - SCAN_SMOOTH_WINDOW_NS);
            while (!ring.isEmpty() && ring.peekFirst().measuredAtNs <= cutoff) {
                ring.removeFirst();
            }
            if (latest.isPresent()) {
                AuxChannelScan.Result res = latest.get();
                if (res.measuredAtNs() > lastScanMeasuredNs[sub]) {
                    ring.addLast(new ScanSample(res.measuredAtNs(), res.busyFraction()));
                    lastScanMeasuredNs[sub] = res.measuredAtNs();
                }
            }
            if (latest.isEmpty() || ring.isEmpty()) {
                allBandsFresh = false;
            } else {
                secBusy[sub] = ring.stream().mapToDouble(s -> s.busyFraction).average().orElse(0.0);
            }
        }
        if (cca != null && currentMode == ApCapabilityMode.HCM && allBandsFresh) {
            double w = cca.wide.expected();
            return new WideOccupancy(primary, w, cca.wide.conservative(), cca.wide.lower(), false);
        }
        if (!allBandsFresh) {
            if (cca == null) {
                return new WideOccupancy(0.0, 0.0, 0.0, 0.0, false);
            }
            double floor = Math.max(primary, cca.wide.lower());
            return new WideOccupancy(primary,
                    Math.max(floor, UNKNOWN_WIDE_EXPECTED),
                    Math.max(floor, UNKNOWN_WIDE_CONSERVATIVE),
                    floor, true);
        }
        double floor = cca == null ? primary : Math.max(primary, cca.wide.lower());
        double optimistic = Math.max(floor, Math.max(secBusy[1], Math.max(secBusy[2], secBusy[3])));
        double independentIdle = (1.0 - primary) * (1.0 - secBusy[1]) * (1.0 - secBusy[2]) * (1.0 - secBusy[3]);
        double expected = Math.max(optimistic, 1.0 - independentIdle);
        double conservative = Math.min(1.0, Math.max(expected, primary + secBusy[1] + secBusy[2] + secBusy[3]));
        return new WideOccupancy(primary, expected, conservative, optimistic, false);
    }

    /** 硬件模式切换真正完成时重置驻留起点与保护期。 */
    public void onSwitchCompleted(long nowNs, ApCapabilityMode newMode) {
        this.residenceStartedNs = nowNs;
        this.afterSwitch = true;
        if (!options.residencyEnabled()) {
            this.residenceEligibleAtNs = nowNs;
        } else {
            long holdNs = options.minimumResidencyNs();
            if (pendingSwitchReason == Reason.ECONOMICAL_SWITCH && pendingEconomicPaybackNs > holdNs
                    && pendingEconomicPaybackNs < periodNs) {
                holdNs = pendingEconomicPaybackNs;
            }
            this.residenceEligibleAtNs = nowNs + Math.min(holdNs, Long.MAX_VALUE - nowNs);
        }
        this.pendingSwitchReason = null;
        this.pendingEconomicPaybackNs = 0L;
    }

    public Decision decide(long nowNs, ApCapabilityMode currentMode, long activeSwitchNs, long localWaitNs,
                           boolean currentExternalBusy, List<Observation> observations,
                           List<CandidateForecast> candidates) {
        if (candidates.size() != 2 || candidates.get(0).mode != ApCapabilityMode.LCM
                || candidates.get(1).mode != ApCapabilityMode.HCM) {
            throw new IllegalArgumentException("CA-SDPS requires [LCM, HCM] candidate forecasts");
        }
        WindowObservation window = observeTrafficWindow(currentMode, activeSwitchNs > 0, observations);
        int keepIndex = currentMode == ApCapabilityMode.LCM ? 0 : 1;
        CandidateForecast keepForecast = candidates.get(keepIndex);
        CandidateForecast changeForecast = candidates.get(1 - keepIndex);
        ApCapabilityMode candidateMode = changeForecast.mode;

        Cost keepExp = evaluateCost(periodNs, localWaitNs, currentExternalBusy, currentMode, currentMode,
                keepForecast.expected, keepForecast.expected);
        Cost changeExp = evaluateCost(periodNs, localWaitNs, currentExternalBusy, currentMode, candidateMode,
                changeForecast.expected, keepForecast.expected);
        Cost keepOpt = evaluateCost(periodNs, localWaitNs, currentExternalBusy, currentMode, currentMode,
                keepForecast.optimistic, keepForecast.optimistic);
        Cost changeCons = evaluateCost(periodNs, localWaitNs, currentExternalBusy, currentMode, candidateMode,
                changeForecast.conservative, keepForecast.conservative);

        Settlement central = settlePair(keepExp, changeExp, currentMode);
        Settlement robust = settlePair(keepOpt, changeCons, currentMode);

        BigDecimal returnPremiumUj = options.residencyEnabled()
                ? switchPremiumUj(switching.profileFrom(candidateMode), energyModel.powerFor(candidateMode).idleW())
                : BigDecimal.ZERO;
        double reserveUj = Math.max(0.0, returnPremiumUj.doubleValue());
        double netSavingUj = central.savingUj - reserveUj;
        double robustSavingUj = Math.min(netSavingUj, robust.savingUj - reserveUj);
        double effectiveMarginUj = options.energyMarginUj()
                + (afterSwitch && options.residencyEnabled() ? options.reverseMarginUj() : 0.0);

        long paybackNs = computePaybackNs(currentMode, candidateMode, keepForecast, changeForecast,
                effectiveMarginUj, returnPremiumUj);
        double availableAfterSwitchNs = Math.max(0.0,
                periodNs - localWaitNs - changeExp.ccaWaitNs
                        - switching.profileFrom(currentMode).delayNs()
                        - switching.profileFrom(candidateMode).delayNs());

        Reason reason = selectReason(nowNs, currentMode, activeSwitchNs, window, keepForecast, changeForecast,
                keepExp, changeExp, netSavingUj, robustSavingUj, effectiveMarginUj, paybackNs, availableAfterSwitchNs);

        ApCapabilityMode target = reason.requestsChange() ? candidateMode : currentMode;
        if (reason.requestsChange()) {
            pendingSwitchReason = reason;
            pendingEconomicPaybackNs = paybackNs == Long.MAX_VALUE ? 0L : paybackNs;
        }
        return new Decision(nowNs, currentMode, target, reason, keepForecast.expected.demandBits,
                central.keepCompleteUj, central.changeCompleteUj, reserveUj, netSavingUj, robustSavingUj,
                effectiveMarginUj, paybackNs, window.deficitWindows, keepForecast.saturatedMbps,
                changeForecast.saturatedMbps);
    }

    private Reason selectReason(long nowNs, ApCapabilityMode currentMode, long activeSwitchNs,
                                WindowObservation window, CandidateForecast keep, CandidateForecast change,
                                Cost keepExp, Cost changeExp, double netSavingUj, double robustSavingUj,
                                double marginUj, long paybackNs, double availableNs) {
        if (activeSwitchNs > 0) {
            return Reason.SWITCH_IN_PROGRESS;
        }
        if (afterSwitch && nowNs == residenceStartedNs) {
            return Reason.SAME_TICK_GUARD;
        }

        // 步骤 1：慢档容量饱和安全兜底（连续两周期供不应求且候选档容量更高）
        if (options.capacityEnabled() && window.deficitWindows >= REQUIRED_DEFICIT_WINDOWS) {
            double referenceBits = Math.max(keepExp.windowSuccessBits, window.measuredServiceMbps * periodNs / 1_000.0);
            double typicalPacketBits = keep.expected.demandPackets > 0
                    ? keep.expected.demandBits / Math.max(1.0, keep.expected.demandPackets) : 12_000.0;
            double minGainBits = Math.max(typicalPacketBits, referenceBits * MIN_SERVICE_GAIN_FRACTION);
            if (!change.channelIncomplete && changeExp.transitionFits
                    && change.saturatedMbps > keep.saturatedMbps + EPSILON
                    && changeExp.windowSuccessBits - referenceBits >= minGainBits
                    && changeExp.unservedBits + EPSILON < keepExp.unservedBits) {
                return Reason.CAPACITY_RECOVERY;
            }
        }

        // 步骤 2：同等业务完整结算能耗可行性检查
        if (!changeExp.transitionFits) {
            return Reason.TRANSITION_OUTSIDE_WINDOW;
        }
        if (!Double.isFinite(changeExp.totalUj)) {
            return Reason.ALTERNATIVE_UNSERVICEABLE;
        }

        if (!options.residencyEnabled()) {
            double rawSaving = Double.isFinite(keepExp.totalUj) ? netSavingUj : Double.POSITIVE_INFINITY;
            return rawSaving > options.energyMarginUj() ? Reason.ECONOMICAL_SWITCH : Reason.KEEP_LOWER_COST;
        }

        // 步骤 3：回切溢价、容量余量、信道不确定性与最小驻留滞回校验
        if (Double.isFinite(keepExp.totalUj) && !(netSavingUj > marginUj)) {
            return afterSwitch && netSavingUj > options.energyMarginUj()
                    ? Reason.REVERSE_HYSTERESIS : Reason.KEEP_LOWER_COST;
        }
        if (!(robustSavingUj > marginUj)) {
            return keep.channelIncomplete || change.channelIncomplete
                    ? Reason.CHANNEL_UNCERTAIN : Reason.CONSERVATIVE_LOSS;
        }
        // 从 HCM 经济降档回 LCM 时，要求 LCM 保守饱和容量足以消化近期流量上沿，防止刚降档即拥塞。
        if (change.mode == ApCapabilityMode.LCM && keep.expected.demandBits > 0
                && change.conservativeSaturatedMbps + EPSILON < window.upperDemandMbps) {
            return Reason.INSUFFICIENT_HEADROOM;
        }
        if (Double.isFinite(keepExp.totalUj) && (paybackNs == Long.MAX_VALUE || paybackNs > availableNs)) {
            return Reason.PAYBACK_BEYOND_WINDOW;
        }
        if (nowNs < residenceEligibleAtNs) {
            return Reason.RESIDENCY_HOLD;
        }
        return Reason.ECONOMICAL_SWITCH;
    }

    private WindowObservation observeTrafficWindow(ApCapabilityMode currentMode, boolean switchingNow,
                                                   List<Observation> rows) {
        long oldestWaitNs = 0L;
        long dlArrivedBytes = 0L;
        long dlDeliveredBytes = 0L;
        long visibleArrivedBytes = 0L;
        long intervalNs = periodNs;
        double arrivalForecastMbps = 0.0;
        for (Observation row : rows) {
            visibleArrivedBytes += row.arrivalBytes();
            arrivalForecastMbps += row.ewmaArrivalMbps();
            if (row.direction() == Packet.Direction.DL) {
                oldestWaitNs = Math.max(oldestWaitNs, Math.max(0L, row.headWaitNs()));
                dlArrivedBytes += row.arrivalBytes();
                dlDeliveredBytes += row.deliveredBytes();
                intervalNs = row.endNs() - row.startNs();
            }
        }
        double deliveredMbps = intervalNs > 0 ? 8_000.0 * dlDeliveredBytes / intervalNs : 0.0;
        boolean sameSteadyMode = currentMode == previousObservedMode && !switchingNow && intervalNs == periodNs;
        if (sameSteadyMode && oldestWaitNs >= periodNs && dlArrivedBytes > dlDeliveredBytes) {
            measuredServiceMbps = deficitWindows == 0 ? deliveredMbps : 0.5 * (previousDeliveredMbps + deliveredMbps);
            deficitWindows = Math.min(REQUIRED_DEFICIT_WINDOWS, deficitWindows + 1);
        } else {
            deficitWindows = 0;
            measuredServiceMbps = 0.0;
        }
        previousDeliveredMbps = deliveredMbps;
        previousObservedMode = currentMode;

        double visibleArrivalMbps = intervalNs > 0 ? 8_000.0 * visibleArrivedBytes / intervalNs : 0.0;
        if (intervalNs == periodNs) {
            if (Double.isFinite(previousArrivalForecastMbps)) {
                double residual = Math.abs(previousArrivalForecastMbps - visibleArrivalMbps);
                arrivalErrorMbps += alpha * (residual - arrivalErrorMbps);
            }
            previousArrivalForecastMbps = arrivalForecastMbps;
        }
        double upperDemandMbps = Math.max(visibleArrivalMbps, arrivalForecastMbps + arrivalErrorMbps);
        return new WindowObservation(deficitWindows, measuredServiceMbps, upperDemandMbps);
    }

    private Cost evaluateCost(long horizonNs, long localWaitNs, boolean currentExternalBusy,
                              ApCapabilityMode sourceMode, ApCapabilityMode targetMode,
                              ServiceWork work, ServiceWork currentModeWork) {
        ApEnergyModel.Power sourcePower = energyModel.powerFor(sourceMode);
        ApEnergyModel.Power modePower = energyModel.powerFor(targetMode);
        boolean changing = sourceMode != targetMode;
        double remainingAfterLocalNs = Math.max(0.0, horizonNs - localWaitNs);
        double ccaWaitNs = changing && currentExternalBusy
                ? remainingAfterLocalNs * Math.max(0.0, currentModeWork.busyFraction) : 0.0;
        double beforeSwitchNs = Math.max(0.0, remainingAfterLocalNs - ccaWaitNs);
        long requiredSwitchNs = changing ? switching.profileFrom(sourceMode).delayNs() : 0L;
        boolean fits = !changing || requiredSwitchNs < beforeSwitchNs;
        double switchNs = Math.min((double) requiredSwitchNs, beforeSwitchNs);
        double serviceWindowNs = Math.max(0.0, beforeSwitchNs - switchNs);

        double radioAvailableNs = serviceWindowNs * Math.max(0.0, 1.0 - work.busyFraction);
        double served = work.workNs <= 0.0 ? 1.0 : Math.min(1.0, radioAvailableNs / work.workNs);
        double windowSuccessBits = Math.min(work.demandBits, work.successBits * served);
        double unservedBits = Math.max(0.0, work.demandBits - windowSuccessBits);

        double txServiceNs = work.txNs * served;
        double rxServiceNs = work.rxNs * served;
        double idleServiceNs = Math.max(0.0, serviceWindowNs - txServiceNs - rxServiceNs);

        // 共享的在途前缀对保持/切换完全一致，按原档基础功耗计入以保证时间与能量守恒。
        double prefixUj = energyUj(localWaitNs + ccaWaitNs, sourcePower.idleW().doubleValue());
        double switchUj = changing ? energyUj(switchNs, switching.powerFrom(sourceMode).doubleValue()) : 0.0;
        double serviceUj = energyUj(txServiceNs, modePower.txW().doubleValue())
                + energyUj(rxServiceNs, modePower.rxW().doubleValue())
                + energyUj(idleServiceNs, modePower.idleW().doubleValue());
        double windowUj = prefixUj + switchUj + serviceUj;

        double tailNs = 0.0;
        double tailUj = 0.0;
        if (unservedBits > EPSILON) {
            if (work.successBits <= EPSILON || work.busyFraction >= 1.0 - EPSILON) {
                tailNs = Double.POSITIVE_INFINITY;
                tailUj = Double.POSITIVE_INFINITY;
            } else {
                double scale = unservedBits / work.successBits;
                tailNs = work.workNs * scale / (1.0 - work.busyFraction);
                double tailTxNs = work.txNs * scale;
                double tailRxNs = work.rxNs * scale;
                double tailIdleNs = Math.max(0.0, tailNs - tailTxNs - tailRxNs);
                tailUj = energyUj(tailTxNs, modePower.txW().doubleValue())
                        + energyUj(tailRxNs, modePower.rxW().doubleValue())
                        + energyUj(tailIdleNs, modePower.idleW().doubleValue());
            }
        }
        double totalUj = fits ? windowUj + tailUj : Double.POSITIVE_INFINITY;
        double lcmNs = (sourceMode == ApCapabilityMode.LCM ? localWaitNs + ccaWaitNs : 0.0)
                + (targetMode == ApCapabilityMode.LCM ? serviceWindowNs + tailNs : 0.0);
        return new Cost(fits, windowSuccessBits, unservedBits, ccaWaitNs, switchNs, windowUj, tailNs, tailUj, totalUj, lcmNs);
    }

    private Settlement settlePair(Cost keep, Cost change, ApCapabilityMode sourceMode) {
        if (!Double.isFinite(change.totalUj)) {
            return new Settlement(keep.totalUj, Double.POSITIVE_INFINITY, Double.NEGATIVE_INFINITY);
        }
        if (!Double.isFinite(keep.totalUj)) {
            return new Settlement(Double.POSITIVE_INFINITY, change.totalUj, Double.POSITIVE_INFINITY);
        }
        boolean sourceLcm = sourceMode == ApCapabilityMode.LCM;
        double keepIdleW = energyModel.powerFor(sourceMode).idleW().doubleValue();
        double changeIdleW = energyModel.powerFor(ApModeSwitch.otherMode(sourceMode)).idleW().doubleValue();

        double keepBaseUj = keep.totalUj + energyUj(keep.lcmNs, scanDutyPowerW);
        double changeBaseUj = change.totalUj + energyUj(change.lcmNs, scanDutyPowerW);

        // 对齐两模式排空共同结束时刻，给先排空一方补齐空闲监听（及 LCM 扫描）电费。
        double completionTailNs = Math.max(keep.tailNs, change.tailNs);
        double keepPadUj = energyUj(completionTailNs - keep.tailNs, keepIdleW + (sourceLcm ? scanDutyPowerW : 0.0));
        double changePadUj = energyUj(completionTailNs - change.tailNs, changeIdleW + (sourceLcm ? 0.0 : scanDutyPowerW));
        double keepCompleteUj = keepBaseUj + keepPadUj;
        double changeCompleteUj = changeBaseUj + changePadUj;
        double savingUj = keepCompleteUj - changeCompleteUj;
        return new Settlement(keepCompleteUj, changeCompleteUj, savingUj);
    }

    private long computePaybackNs(ApCapabilityMode source, ApCapabilityMode target,
                                  CandidateForecast keep, CandidateForecast change,
                                  double marginUj, BigDecimal returnPremiumUj) {
        BigDecimal entryPremiumUj = switchPremiumUj(switching.profileFrom(source), energyModel.powerFor(source).idleW());
        BigDecimal extraUj = entryPremiumUj.max(BigDecimal.ZERO)
                .add(returnPremiumUj.max(BigDecimal.ZERO))
                .add(BigDecimal.valueOf(marginUj));

        BigDecimal savingWatts;
        if (keep.expected.demandBits <= EPSILON) {
            double scanDelta = source == ApCapabilityMode.LCM ? scanDutyPowerW : -scanDutyPowerW;
            savingWatts = energyModel.powerFor(source).idleW()
                    .subtract(energyModel.powerFor(target).idleW())
                    .add(BigDecimal.valueOf(scanDelta));
        } else {
            Cost keepSteady = evaluateCost(periodNs, 0L, false, source, source, keep.expected, keep.expected);
            Cost changeSteady = evaluateCost(periodNs, 0L, false, target, target, change.expected, change.expected);
            if (!Double.isFinite(keepSteady.totalUj)) {
                return 0L;
            }
            if (!Double.isFinite(changeSteady.totalUj)) {
                return Long.MAX_VALUE;
            }
            double keepSteadyUj = keepSteady.totalUj
                    + (source == ApCapabilityMode.LCM ? energyUj(periodNs + keepSteady.tailNs, scanDutyPowerW) : 0.0);
            double changeSteadyUj = changeSteady.totalUj
                    + (target == ApCapabilityMode.LCM ? energyUj(periodNs + changeSteady.tailNs, scanDutyPowerW) : 0.0);
            double completionTail = Math.max(keepSteady.tailNs, changeSteady.tailNs);
            keepSteadyUj += energyUj(completionTail - keepSteady.tailNs,
                    energyModel.powerFor(source).idleW().doubleValue() + (source == ApCapabilityMode.LCM ? scanDutyPowerW : 0.0));
            changeSteadyUj += energyUj(completionTail - changeSteady.tailNs,
                    energyModel.powerFor(target).idleW().doubleValue() + (target == ApCapabilityMode.LCM ? scanDutyPowerW : 0.0));
            double totalHorizonNs = periodNs + completionTail;
            double watts = (keepSteadyUj - changeSteadyUj) * 1_000.0 / totalHorizonNs;
            savingWatts = Double.isFinite(watts) ? BigDecimal.valueOf(watts) : BigDecimal.ZERO;
        }
        if (savingWatts.signum() <= 0) {
            return Long.MAX_VALUE;
        }
        BigDecimal ticks = extraUj.max(BigDecimal.ZERO).movePointRight(3).divide(savingWatts, 0, RoundingMode.CEILING);
        return ticks.min(BigDecimal.valueOf(Long.MAX_VALUE)).longValueExact();
    }

    private static BigDecimal switchPremiumUj(ApModeSwitch.Profile profile, BigDecimal idleW) {
        return profile.powerW().subtract(idleW).multiply(BigDecimal.valueOf(profile.delayNs(), 3));
    }

    private static double energyUj(double durationNs, double powerW) {
        return durationNs <= 0.0 || powerW == 0.0 ? 0.0 : durationNs / 1_000.0 * powerW;
    }

    public static final class WideOccupancy {
        public final double primaryBusy, wideExpectedBusy, wideConservativeBusy, wideOptimisticBusy;
        public final boolean wideIncomplete;

        public WideOccupancy(double primaryBusy, double wideExpectedBusy, double wideConservativeBusy,
                             double wideOptimisticBusy, boolean wideIncomplete) {
            this.primaryBusy = primaryBusy;
            this.wideExpectedBusy = wideExpectedBusy;
            this.wideConservativeBusy = wideConservativeBusy;
            this.wideOptimisticBusy = wideOptimisticBusy;
            this.wideIncomplete = wideIncomplete;
        }
    }

    public static final class Decision {
        public final long timeNs;
        public final ApCapabilityMode currentMode;
        public final ApCapabilityMode targetMode;
        public final Reason reason;
        public final double demandBits;
        public final double keepCompleteUj;
        public final double changeCompleteUj;
        public final double returnReserveUj;
        public final double netSavingUj;
        public final double robustSavingUj;
        public final double marginUj;
        public final long paybackNs;
        public final int deficitWindows;
        public final double keepSaturatedMbps;
        public final double changeSaturatedMbps;

        private Decision(long timeNs, ApCapabilityMode currentMode, ApCapabilityMode targetMode, Reason reason,
                         double demandBits, double keepCompleteUj, double changeCompleteUj, double returnReserveUj,
                         double netSavingUj, double robustSavingUj, double marginUj, long paybackNs,
                         int deficitWindows, double keepSaturatedMbps, double changeSaturatedMbps) {
            this.timeNs = timeNs;
            this.currentMode = currentMode;
            this.targetMode = targetMode;
            this.reason = reason;
            this.demandBits = demandBits;
            this.keepCompleteUj = keepCompleteUj;
            this.changeCompleteUj = changeCompleteUj;
            this.returnReserveUj = returnReserveUj;
            this.netSavingUj = netSavingUj;
            this.robustSavingUj = robustSavingUj;
            this.marginUj = marginUj;
            this.paybackNs = paybackNs;
            this.deficitWindows = deficitWindows;
            this.keepSaturatedMbps = keepSaturatedMbps;
            this.changeSaturatedMbps = changeSaturatedMbps;
        }
    }

    private static final class ScanSample {
        private final long measuredAtNs;
        private final double busyFraction;

        private ScanSample(long measuredAtNs, double busyFraction) {
            this.measuredAtNs = measuredAtNs;
            this.busyFraction = busyFraction;
        }
    }

    private static final class WindowObservation {
        private final int deficitWindows;
        private final double measuredServiceMbps;
        private final double upperDemandMbps;

        private WindowObservation(int deficitWindows, double measuredServiceMbps, double upperDemandMbps) {
            this.deficitWindows = deficitWindows;
            this.measuredServiceMbps = measuredServiceMbps;
            this.upperDemandMbps = upperDemandMbps;
        }
    }

    private static final class Cost {
        private final boolean transitionFits;
        private final double windowSuccessBits, unservedBits, ccaWaitNs, switchNs, windowUj, tailNs, tailUj, totalUj, lcmNs;

        private Cost(boolean transitionFits, double windowSuccessBits, double unservedBits, double ccaWaitNs,
                     double switchNs, double windowUj, double tailNs, double tailUj, double totalUj, double lcmNs) {
            this.transitionFits = transitionFits;
            this.windowSuccessBits = windowSuccessBits;
            this.unservedBits = unservedBits;
            this.ccaWaitNs = ccaWaitNs;
            this.switchNs = switchNs;
            this.windowUj = windowUj;
            this.tailNs = tailNs;
            this.tailUj = tailUj;
            this.totalUj = totalUj;
            this.lcmNs = lcmNs;
        }
    }

    private static final class Settlement {
        private final double keepCompleteUj, changeCompleteUj, savingUj;

        private Settlement(double keepCompleteUj, double changeCompleteUj, double savingUj) {
            this.keepCompleteUj = keepCompleteUj;
            this.changeCompleteUj = changeCompleteUj;
            this.savingUj = savingUj;
        }
    }
}
