package edu.suda.fttr.simulator;

import edu.suda.fttr.config.ConfigLoader;
import edu.suda.fttr.trace.TraceLogger;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class CaSdpsSimulationTest {
    private static final List<String> COMMON = List.of(
            "sfu.count=1", "sta.count=1", "sta.1.sfu.id=1",
            "traffic.direction=DL", "traffic.mode=manual", "fiber.delay.us=0", "packet.bytes=1500",
            "wifi.model=he-su", "sfu.1.wifi.ap.mode=LCM",
            "wifi.mac.exchange=data-sifs-ack", "wifi.mac.access=edca-multi-ac",
            "wifi.mac.sifs.us=16", "wifi.mac.slot.us=9", "wifi.mac.ack.rate.mbps=24",
            "wifi.mac.ack.timeout.us=60", "wifi.mac.retry.max=2", "wifi.mac.edca.seed=223019",
            "wifi.mac.edca.BE.aifsn=3", "wifi.mac.ampdu.enabled=true", "wifi.mac.ampdu.max-mpdus=8",
            "wifi.ap.activity.enabled=true", "wifi.ap.energy.enabled=true",
            "wifi.ap.energy.lcm.idle.w=6.96", "wifi.ap.energy.lcm.tx.w=12.96", "wifi.ap.energy.lcm.rx.w=7.92",
            "wifi.ap.energy.hcm.idle.w=7.92", "wifi.ap.energy.hcm.tx.w=15.00", "wifi.ap.energy.hcm.rx.w=12.00",
            "wifi.ap.switch.enabled=true",
            "wifi.ap.switch.lcm-to-hcm.delay.us=40.125", "wifi.ap.switch.lcm-to-hcm.power.w=11.50",
            "wifi.ap.switch.hcm-to-lcm.delay.us=25.250", "wifi.ap.switch.hcm-to-lcm.power.w=8.75");

    @Test
    void stepWorkloadSwitchesUpUnderHeavyLoadAndReturnsToLcmWhenIdle(@TempDir Path dir) throws IOException {
        List<Integer> arrivals = new ArrayList<>();
        // 0..10 ms: 10 Mbps (1200 us 间隔) -> 保持 LCM
        for (int t = 100; t < 10_000; t += 1_200) {
            arrivals.add(t);
        }
        // 10..25 ms: 60 Mbps (200 us 间隔) -> 升入 HCM
        for (int t = 10_000; t < 25_000; t += 200) {
            arrivals.add(t);
        }
        // 25..80 ms: 空载，等待保守收益界也确认降档有利。
        String arrivalCsv = arrivals.stream().map(String::valueOf).collect(Collectors.joining(","));

        List<String> trace = run(dir, "step.properties",
                "wifi.ap.control.policy=ca-sdps",
                "wifi.ap.activity.window.us=80000",
                "packet.arrival.us=" + arrivalCsv);

        List<String> switches = events(trace, "WIFI_AP_SWITCH_END").stream()
                .map(r -> field(r, "to_mode")).collect(Collectors.toList());
        assertTrue(switches.contains("HCM"), "Expected switch up to HCM during 60 Mbps burst");
        assertEquals("LCM", switches.get(switches.size() - 1), "Expected return to LCM during idle period");
        assertEquals(arrivals.size(), events(trace, "DELIVERED").size());
    }

    @Test
    void secondaryHiddenInterferenceStaysInCleanLcmSavingEnergyOverBlindFixedThreshold(@TempDir Path dir)
            throws IOException {
        // 36 Mbps 流量（> 31 Mbps 固定阈值，但 < LCM 70 Mbps 容量上限）：
        // 次信道 3 存在接收端强干扰（AP 侧 -90 dBm 不触发 CCA，STA 侧 -65 dBm 导致宽带高误包重传）。
        List<Integer> arrivals = new ArrayList<>();
        for (int t = 50; t < 30_000; t += 333) {
            arrivals.add(t);
        }
        String arrivalCsv = arrivals.stream().map(String::valueOf).collect(Collectors.joining(","));
        String truth = "1,1,0,0,30,-1,false,-95;1,1,1,0,30,-1,false,-95;1,1,2,0,30,-1,false,-95;1,1,3,0,30,-1,false,-95";
        String feedback = List.of(4750, 9750, 14750, 19750, 24750).stream()
                .flatMap(t -> List.of(0, 1, 2, 3).stream().map(sub -> "1,1," + sub + "," + t + ",100,6000"))
                .collect(Collectors.joining(";"));
        String scans = List.of(3100, 8100, 13100, 18100, 23100).stream()
                .flatMap(t -> List.of(1, 2, 3).stream().map(sub -> "1," + sub + "," + (t + (sub - 1) * 430) + ",400,6000"))
                .collect(Collectors.joining(";"));

        String secondaryTimeline = "1,1,0,40000,-90,-50;1,2,0,40000,-90,-50;1,3,0,40000,-90,-50";
        List<String> fixedTrace = run(dir, "fixed-sec-per.properties",
                "wifi.ap.control.policy=fixed-threshold", "wifi.ap.control.threshold.mbps=31",
                "wifi.ap.activity.window.us=40000",
                "wifi.channel.observation.enabled=true", "wifi.channel.passive.enabled=true",
                "wifi.channel.truth=" + truth,
                "wifi.phy.per.enabled=true", "wifi.phy.per.seed=223019", "wifi.phy.per.source=TEST",
                "wifi.phy.per.curves=7,-12,1;7,10,0.5;7,30,0", "wifi.phy.per.frequency.model=subchannel-blocks",
                "wifi.channel.interference.enabled=true", "wifi.channel.interference.cca.threshold.dbm=-82",
                "wifi.channel.interference.timeline=" + secondaryTimeline,
                "wifi.channel.feedback=" + feedback,
                "packet.arrival.us=" + arrivalCsv);

        List<String> caTrace = run(dir, "ca-sec-per.properties",
                "wifi.ap.control.policy=ca-sdps",
                "wifi.ap.activity.window.us=40000",
                "wifi.channel.observation.enabled=true", "wifi.channel.passive.enabled=true",
                "wifi.channel.truth=" + truth,
                "wifi.phy.per.enabled=true", "wifi.phy.per.seed=223019", "wifi.phy.per.source=TEST",
                "wifi.phy.per.curves=7,-12,1;7,10,0.5;7,30,0", "wifi.phy.per.frequency.model=subchannel-blocks",
                "wifi.channel.interference.enabled=true", "wifi.channel.interference.cca.threshold.dbm=-82",
                "wifi.channel.interference.timeline=" + secondaryTimeline,
                "wifi.channel.feedback=" + feedback,
                "wifi.channel.scan.power.w=0.5", "wifi.channel.scan.schedule=" + scans,
                "packet.arrival.us=" + arrivalCsv);

        double fixedEnergyUj = Double.parseDouble(summaryField(fixedTrace, "WIFI_AP_ENERGY_NETWORK", "total_energy_uj"));
        double caEnergyUj = Double.parseDouble(summaryField(caTrace, "WIFI_AP_ENERGY_NETWORK", "total_energy_uj"));
        double scanUj = Double.parseDouble(summaryField(caTrace, "WIFI_CHANNEL_OVERHEAD", "scan_energy_uj"));
        int fixedDelivered = events(fixedTrace, "DELIVERED").size();
        int caDelivered = events(caTrace, "DELIVERED").size();

        assertEquals(arrivals.size(), caDelivered, "CA-SDPS should deliver all packets cleanly on LCM");
        assertTrue(caDelivered > fixedDelivered, "Blind HCM should suffer severe losses on interfered secondary channels");
        assertTrue(events(caTrace, "WIFI_AP_SWITCH_END").isEmpty(), "CA-SDPS should stay in clean LCM");
        assertTrue((caEnergyUj + scanUj) / caDelivered < fixedEnergyUj / Math.max(1, fixedDelivered),
                "CA-SDPS energy per delivered packet should be much lower than blind fixed-threshold");

        // 关闭信道感知消融开关后，CA-SDPS 看不到次信道误包，将像固定门限一样升入 HCM。
        List<String> noChannelTrace = run(dir, "ca-no-channel.properties",
                "wifi.ap.control.policy=ca-sdps", "wifi.ap.control.ca.channel.enabled=false",
                "wifi.ap.activity.window.us=40000",
                "wifi.channel.observation.enabled=true", "wifi.channel.passive.enabled=true",
                "wifi.channel.truth=" + truth,
                "wifi.phy.per.enabled=true", "wifi.phy.per.seed=223019", "wifi.phy.per.source=TEST",
                "wifi.phy.per.curves=7,-12,1;7,10,0.5;7,30,0", "wifi.phy.per.frequency.model=subchannel-blocks",
                "wifi.channel.interference.enabled=true", "wifi.channel.interference.cca.threshold.dbm=-82",
                "wifi.channel.interference.timeline=" + secondaryTimeline,
                "wifi.channel.feedback=" + feedback,
                "packet.arrival.us=" + arrivalCsv);
        assertTrue(events(noChannelTrace, "WIFI_AP_SWITCH_END").stream()
                .anyMatch(line -> "HCM".equals(field(line, "to_mode"))));
    }

    @Test
    void onlineDecisionDoesNotDependOnFutureArrivalsAfterDecisionTick(@TempDir Path dir) throws IOException {
        List<String> shortFuture = run(dir, "causal-a.properties",
                "wifi.ap.control.policy=ca-sdps", "wifi.ap.activity.window.us=15000",
                "packet.arrival.us=200,600,1000,2000,3000,4000");
        List<String> heavyFuture = run(dir, "causal-b.properties",
                "wifi.ap.control.policy=ca-sdps", "wifi.ap.activity.window.us=15000",
                "packet.arrival.us=200,600,1000,2000,3000,4000,5100,5200,5300,5400,5500,5600,5700,5800");

        String firstDecisionA = events(shortFuture, "WIFI_AP_CA_DECISION").get(0);
        String firstDecisionB = events(heavyFuture, "WIFI_AP_CA_DECISION").get(0);
        assertEquals(firstDecisionA, firstDecisionB, "Decision at 5 ms must be strictly causal");
    }

    private static List<String> run(Path dir, String name, String... overrides) throws IOException {
        List<String> lines = new ArrayList<>(COMMON);
        lines.addAll(Arrays.asList(overrides));
        Path file = dir.resolve(name);
        Files.write(file, lines, StandardCharsets.UTF_8);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        Simulator.run(ConfigLoader.load(file), new TraceLogger(new PrintStream(out, true, StandardCharsets.UTF_8)));
        return List.of(out.toString(StandardCharsets.UTF_8).split("\\R"));
    }

    @Test
    void externalCcaReleaseExactlyAtDecisionBoundaryDoesNotBreakTrafficWindow(@TempDir Path dir) throws IOException {
        List<String> trace = run(dir, "cca-boundary.properties",
                "wifi.ap.control.policy=ca-sdps",
                "wifi.ap.activity.window.us=12000",
                "wifi.mac.edca.BE.cwmin=0",
                "wifi.channel.observation.enabled=true",
                "wifi.channel.passive.enabled=true",
                "wifi.channel.truth=1,1,0,0,30,-1,false,-95;1,1,1,0,30,-1,false,-95;1,1,2,0,30,-1,false,-95;1,1,3,0,30,-1,false,-95",
                "wifi.phy.per.enabled=true", "wifi.phy.per.seed=223019", "wifi.phy.per.source=TEST",
                "wifi.phy.per.curves=7,-12,1;7,10,0.5;7,30,0", "wifi.phy.per.frequency.model=subchannel-blocks",
                "wifi.channel.interference.enabled=true",
                "wifi.channel.interference.cca.threshold.dbm=-82",
                "wifi.channel.interference.timeline=1,0,3500,5000,-74,-81",
                "packet.arrival.us=3600,6000");
        assertEquals(2, events(trace, "DELIVERED").size());
    }

    private static List<String> events(List<String> lines, String eventName) {
        String token = "event=" + eventName + " ";
        return lines.stream().filter(l -> l.contains(token) || l.endsWith("event=" + eventName))
                .collect(Collectors.toList());
    }

    private static String summaryField(List<String> lines, String summaryName, String key) {
        String prefix = "summary=" + summaryName + " ";
        String line = lines.stream().filter(l -> l.startsWith(prefix)).findFirst().orElseThrow();
        return field(line, key);
    }

    private static String field(String line, String key) {
        Map<String, String> kv = new HashMap<>();
        for (String part : line.split(" ")) {
            int eq = part.indexOf('=');
            if (eq > 0) {
                kv.put(part.substring(0, eq), part.substring(eq + 1));
            }
        }
        return kv.get(key);
    }
}
