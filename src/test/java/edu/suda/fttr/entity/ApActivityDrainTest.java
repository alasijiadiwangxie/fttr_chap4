package edu.suda.fttr.entity;

import edu.suda.fttr.phy.ApCapabilityMode;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

class ApActivityDrainTest {
    @Test
    void emitsPhysicalTransitionAfterFixedAccountingWindow() {
        var activity = new ApActivity(ApCapabilityMode.LCM, 100);
        activity.begin(90, ApActivity.State.TX);
        var ended = activity.end(110, ApActivity.State.TX);
        assertNotNull(ended);
        assertEquals(ApActivity.State.TX, ended.from());
        assertEquals(ApActivity.State.IDLE, ended.to());
        var totals = activity.finish(120);
        assertEquals(90, totals.forMode(ApCapabilityMode.LCM).idleNs());
        assertEquals(10, totals.forMode(ApCapabilityMode.LCM).txNs());
    }
}
