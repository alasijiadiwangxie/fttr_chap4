package edu.suda.fttr.energy;

import edu.suda.fttr.channel.AuxChannelScan;
import edu.suda.fttr.energy.ApModePredictor.CandidateForecast;
import edu.suda.fttr.energy.ApModePredictor.ServiceWork;
import edu.suda.fttr.entity.AccessCategory;
import edu.suda.fttr.entity.ApEnergyModel;
import edu.suda.fttr.entity.ApModeController;
import edu.suda.fttr.entity.ApModeController.CaOptions;
import edu.suda.fttr.entity.ApModeSwitch;
import edu.suda.fttr.entity.ApTrafficObserver;
import edu.suda.fttr.entity.Packet;
import edu.suda.fttr.phy.ApCapabilityMode;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class CaSdpsPolicyTest {
    private static final ApEnergyModel PAPER_POWER = new ApEnergyModel(
            new ApEnergyModel.Power(new BigDecimal("6.96"), new BigDecimal("12.96"), new BigDecimal("7.92")),
            new ApEnergyModel.Power(new BigDecimal("7.92"), new BigDecimal("15.00"), new BigDecimal("12.00")));
    private static final ApModeSwitch.Settings SWITCHING = new ApModeSwitch.Settings(Map.of(),
            new ApModeSwitch.Profile(40_125L, new BigDecimal("11.50")),
            new ApModeSwitch.Profile(25_250L, new BigDecimal("8.75")));

    @Test
    void idlePaybackMatchesExactRoundTripAnalyticalFormula() {
        var settings = controlSettings(CaOptions.DEFAULT);
        var noScanPolicy = new CaSdpsPolicy(PAPER_POWER, SWITCHING, settings, ApCapabilityMode.HCM, 0.0);
        var idleCandidates = List.of(idleCandidate(ApCapabilityMode.LCM, 70.0), idleCandidate(ApCapabilityMode.HCM, 280.0));

        var noScanDecision = noScanPolicy.decide(5_000_000L, ApCapabilityMode.HCM, 0L, 0L, false, List.of(), idleCandidates);
        // [(8.75-7.92)*25.250 + (11.50-6.96)*40.125] / (7.92-6.96).
        assertEquals(211_589L, noScanDecision.paybackNs);
        assertEquals(CaSdpsPolicy.Reason.ECONOMICAL_SWITCH, noScanDecision.reason);
        assertEquals(ApCapabilityMode.LCM, noScanDecision.targetMode);

        var withScanPolicy = new CaSdpsPolicy(PAPER_POWER, SWITCHING, settings, ApCapabilityMode.HCM, 0.12);
        var withScanDecision = withScanPolicy.decide(5_000_000L, ApCapabilityMode.HCM, 0L, 0L, false, List.of(), idleCandidates);
        assertEquals(241_816L, withScanDecision.paybackNs);
        assertEquals(CaSdpsPolicy.Reason.ECONOMICAL_SWITCH, withScanDecision.reason);
        assertEquals(ApCapabilityMode.LCM, withScanDecision.targetMode);
    }

    @Test
    void scanEnergyIsChargedOnlyWhileLcmIsActuallyActive() {
        var idle = List.of(idleCandidate(ApCapabilityMode.LCM, 70), idleCandidate(ApCapabilityMode.HCM, 280));
        var noScan = new CaSdpsPolicy(PAPER_POWER, SWITCHING, controlSettings(CaOptions.DEFAULT),
                ApCapabilityMode.LCM, 0.0).decide(5_000_000L, ApCapabilityMode.LCM, 0, 1_000_000L,
                false, List.of(), idle);
        var withScan = new CaSdpsPolicy(PAPER_POWER, SWITCHING, controlSettings(CaOptions.DEFAULT),
                ApCapabilityMode.LCM, 0.12).decide(5_000_000L, ApCapabilityMode.LCM, 0, 1_000_000L,
                false, List.of(), idle);
        assertEquals(600.0, withScan.keepCompleteUj - noScan.keepCompleteUj, 1e-6);
        assertEquals(120.0, withScan.changeCompleteUj - noScan.changeCompleteUj, 1e-6);

        var noScanDown = new CaSdpsPolicy(PAPER_POWER, SWITCHING, controlSettings(CaOptions.DEFAULT),
                ApCapabilityMode.HCM, 0.0).decide(5_000_000L, ApCapabilityMode.HCM, 0, 1_000_000L,
                false, List.of(), idle);
        var withScanDown = new CaSdpsPolicy(PAPER_POWER, SWITCHING, controlSettings(CaOptions.DEFAULT),
                ApCapabilityMode.HCM, 0.12).decide(5_000_000L, ApCapabilityMode.HCM, 0, 1_000_000L,
                false, List.of(), idle);
        assertEquals(476.97, withScanDown.changeCompleteUj - noScanDown.changeCompleteUj, 1e-6);
    }

    @Test
    void knownChannelStillRequiresPositiveConservativeSaving() {
        var light = new ServiceWork(100_000, 10, 100_000, 100_000,
                100_000, 100_000, 0, 0);
        var heavy = new ServiceWork(100_000, 10, 100_000, 100_000,
                2_000_000, 2_000_000, 0, 0);
        var forecasts = List.of(
                new CandidateForecast(ApCapabilityMode.LCM, false, 70, 65, light, heavy, light),
                new CandidateForecast(ApCapabilityMode.HCM, false, 280, 260, light, light, light));
        var policy = new CaSdpsPolicy(PAPER_POWER, SWITCHING, controlSettings(CaOptions.DEFAULT),
                ApCapabilityMode.HCM, 0);
        var decision = policy.decide(5_000_000L, ApCapabilityMode.HCM, 0, 0, false,
                List.of(), forecasts);
        assertTrue(decision.netSavingUj > 0);
        assertTrue(decision.robustSavingUj < 0);
        assertEquals(CaSdpsPolicy.Reason.CONSERVATIVE_LOSS, decision.reason);
    }

    @Test
    void completeSettlementPreventsSlowModeFakeSavingViaUnservedBacklog() {
        var policy = new CaSdpsPolicy(PAPER_POWER, SWITCHING, controlSettings(CaOptions.DEFAULT), ApCapabilityMode.LCM, 0.0);
        // 同一份 300 kbit（60 Mbps × 5 ms）需求：LCM 在 5 ms 内仅能发完约 55%，剩余尾账被完整计入。
        var lcmWork = new ServiceWork(300_000.0, 25.0, 300_000.0, 300_000.0, 9_000_000.0, 8_100_000.0, 300_000.0, 0.0);
        var hcmWork = new ServiceWork(300_000.0, 25.0, 300_000.0, 300_000.0, 1_200_000.0, 950_000.0, 150_000.0, 0.0);
        var candidates = List.of(
                new CandidateForecast(ApCapabilityMode.LCM, false, 65.0, 60.0, lcmWork, lcmWork, lcmWork),
                new CandidateForecast(ApCapabilityMode.HCM, false, 280.0, 260.0, hcmWork, hcmWork, hcmWork));

        var decision = policy.decide(5_000_000L, ApCapabilityMode.LCM, 0L, 0L, false, List.of(), candidates);
        assertTrue(decision.keepCompleteUj > decision.changeCompleteUj);
        assertEquals(CaSdpsPolicy.Reason.ECONOMICAL_SWITCH, decision.reason);
        assertEquals(ApCapabilityMode.HCM, decision.targetMode);
    }

    @Test
    void sustainedTwoWindowDeficitTriggersCapacityRecoveryEvenWithoutNetEnergySaving() {
        // 构造极端功率使 HCM 略贵，但 LCM 连续两周期供不应求时仍由容量兜底切入 HCM。
        var expensiveHcm = new ApEnergyModel(
                new ApEnergyModel.Power(new BigDecimal("6.50"), new BigDecimal("8.00"), new BigDecimal("7.00")),
                new ApEnergyModel.Power(new BigDecimal("11.80"), new BigDecimal("15.00"), new BigDecimal("12.00")));
        var policy = new CaSdpsPolicy(expensiveHcm, SWITCHING, controlSettings(CaOptions.DEFAULT), ApCapabilityMode.LCM, 0.0);

        var lcmWork = new ServiceWork(260_000.0, 22.0, 240_000.0, 260_000.0, 7_200_000.0, 6_000_000.0, 300_000.0, 0.35);
        var hcmWork = new ServiceWork(260_000.0, 22.0, 240_000.0, 260_000.0, 1_500_000.0, 1_100_000.0, 200_000.0, 0.35);
        var candidates = List.of(
                new CandidateForecast(ApCapabilityMode.LCM, false, 36.0, 34.0, lcmWork, lcmWork, lcmWork),
                new CandidateForecast(ApCapabilityMode.HCM, false, 175.0, 160.0, hcmWork, hcmWork, hcmWork));

        var observer = new ApTrafficObserver(5_000_000L, 0.25);
        var firstObs = nextDeficitWindow(observer, 0L, 5_000_000L, 1, 20, 12);
        var first = policy.decide(5_000_000L, ApCapabilityMode.LCM, 0L, 0L, false, List.of(firstObs), candidates);
        assertEquals(1, first.deficitWindows);
        assertFalse(first.reason == CaSdpsPolicy.Reason.CAPACITY_RECOVERY);

        var secondObs = nextDeficitWindow(observer, 5_000_000L, 10_000_000L, 100, 20, 12);
        var second = policy.decide(10_000_000L, ApCapabilityMode.LCM, 0L, 0L, false, List.of(secondObs), candidates);
        assertEquals(2, second.deficitWindows);
        assertEquals(CaSdpsPolicy.Reason.CAPACITY_RECOVERY, second.reason);
        assertEquals(ApCapabilityMode.HCM, second.targetMode);
    }

    @Test
    void residencyHoldAndVernierScanSmoothingOperateCausally() {
        var options = new CaOptions(0.0, 2_000_000L, 25.0, true, true, true);
        var policy = new CaSdpsPolicy(PAPER_POWER, SWITCHING, controlSettings(options), ApCapabilityMode.LCM, 0.0);
        var scan = new AuxChannelScan();
        scan.complete(1, 1_000_000L, 1_400_000L, 0L, 7_400_000L);
        scan.complete(2, 1_500_000L, 1_900_000L, 0L, 7_900_000L);
        scan.complete(3, 2_000_000L, 2_400_000L, 400_000L, 8_400_000L);
        var occ1 = policy.observeOccupancy(5_000_000L, ApCapabilityMode.LCM, null, sub -> scan.latest(sub, 5_000_000L));
        assertFalse(occ1.wideIncomplete);
        assertEquals(1.0, occ1.wideExpectedBusy, 1e-9);

        // 下一次扫描次信道 3 恰好落在脉冲间隙（busy=0），游标窗口将两次平均为 0.50 而非突变为 0。
        scan.complete(1, 6_000_000L, 6_400_000L, 0L, 12_400_000L);
        scan.complete(2, 6_500_000L, 6_900_000L, 0L, 12_900_000L);
        scan.complete(3, 7_000_000L, 7_400_000L, 0L, 13_400_000L);
        var occ2 = policy.observeOccupancy(10_000_000L, ApCapabilityMode.LCM, null, sub -> scan.latest(sub, 10_000_000L));
        assertEquals(0.50, occ2.wideExpectedBusy, 1e-9);

        // 刚完成升档至 HCM，在 2 ms 最小驻留期内即使空闲也保持 HCM。
        policy.onSwitchCompleted(4_000_000L, ApCapabilityMode.HCM);
        var idleCandidates = List.of(idleCandidate(ApCapabilityMode.LCM, 70.0), idleCandidate(ApCapabilityMode.HCM, 280.0));
        var held = policy.decide(5_000_000L, ApCapabilityMode.HCM, 0L, 0L, false, List.of(), idleCandidates);
        assertEquals(CaSdpsPolicy.Reason.RESIDENCY_HOLD, held.reason);
        assertEquals(ApCapabilityMode.HCM, held.targetMode);
    }

    private static ApModeController.Settings controlSettings(CaOptions options) {
        return new ApModeController.Settings(
                Map.of(1, ApModeController.Policy.CA_SDPS),
                5_000_000L, 0.25, 31.0, ApModeController.DEFAULT_HYSTERESIS_BAND, options);
    }

    private static CandidateForecast idleCandidate(ApCapabilityMode mode, double satMbps) {
        var zero = new ServiceWork(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
        return new CandidateForecast(mode, false, satMbps, satMbps, zero, zero, zero);
    }

    private static ApTrafficObserver.Observation nextDeficitWindow(ApTrafficObserver observer,
                                                                   long startNs, long endNs, int baseId,
                                                                   int arrivedPkts, int deliveredPkts) {
        long tick = startNs == 0L ? 0L : startNs + 1L;
        List<Packet> batch = new java.util.ArrayList<>();
        for (int i = 0; i < arrivedPkts; i++) {
            Packet pkt = new Packet(baseId + i, 1500, 0L, AccessCategory.BE, Packet.Direction.DL, 1, 1);
            batch.add(pkt);
            observer.enqueue(pkt, tick);
            tick += 10L;
        }
        // 只发走后面到达的报文或队列前缀但保留最早未发报文使队首等待跨越整周期。
        for (int i = 0; i < deliveredPkts; i++) {
            Packet pkt = batch.get(arrivedPkts - 1 - i);
            observer.start(pkt, tick + 10L);
            observer.deliver(pkt, tick + 20L);
            observer.confirm(pkt, tick + 30L);
            tick += 40L;
        }
        return observer.sample(endNs, 2_000_000L, 200_000L).stream()
                .filter(r -> r.direction() == Packet.Direction.DL && r.category() == AccessCategory.BE)
                .findFirst().orElseThrow();
    }
}
