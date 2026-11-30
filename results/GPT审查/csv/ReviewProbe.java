package edu.suda.fttr.simulator;

import edu.suda.fttr.energy.*;
import edu.suda.fttr.energy.ApModePredictor.*;
import edu.suda.fttr.entity.*;
import edu.suda.fttr.link.*;
import edu.suda.fttr.mac.*;
import edu.suda.fttr.phy.*;
import edu.suda.fttr.trace.TraceLogger;
import java.math.BigDecimal;
import java.io.*;
import java.util.*;

public class ReviewProbe {
    static final ApCapabilityMode L=ApCapabilityMode.LCM, H=ApCapabilityMode.HCM;
    static final ApEnergyModel POWER=new ApEnergyModel(
        new ApEnergyModel.Power(new BigDecimal("6.96"),new BigDecimal("12.96"),new BigDecimal("7.92")),
        new ApEnergyModel.Power(new BigDecimal("7.92"),new BigDecimal("15"),new BigDecimal("12")));
    static final ApModeSwitch.Settings SW=new ApModeSwitch.Settings(Map.of(),
        new ApModeSwitch.Profile(40125,new BigDecimal("11.50")),
        new ApModeSwitch.Profile(25250,new BigDecimal("8.75")));
    static ApModeController.Settings control(){return new ApModeController.Settings(Map.of(1,ApModeController.Policy.CA_SDPS),5000000,.25,31);}
    static CaSdpsPolicy policy(ApCapabilityMode mode){return new CaSdpsPolicy(POWER,SW,control(),mode,0);}
    static CandidateForecast candidate(ApCapabilityMode mode,ServiceWork w){return new CandidateForecast(mode,false,150,150,w,w,w);}
    static ServiceWork work(double ns,double tx){return new ServiceWork(60000,5,60000,60000,ns,tx,0,0);}
    static final ServiceWork ZERO=new ServiceWork(0,0,0,0,0,0,0,0);
    public static void main(String[] args) throws Exception {
        if(args.length>0) {
            var config=edu.suda.fttr.config.ConfigLoader.load(java.nio.file.Path.of(args[0]));
            System.out.printf(Locale.ROOT,"ALPHA configuredControl=%.3f actualArrivalEwma=%.3f observationPeriod=%d%n",config.apControl().alpha(),config.apObservationAlpha(),config.apObservationPeriodNs());
            return;
        }
        var idle=List.of(candidate(L,ZERO),candidate(H,ZERO));
        var d=policy(H).decide(5000000,H,0,0,false,List.of(),idle);
        System.out.printf(Locale.ROOT,"RETURN_PREMIUM actual=%.4f expected=182.1675 payback_actual=%d expected=211589%n",d.returnReserveUj,d.paybackNs);

        for (var source : List.of(H,L)) {
            var noScan = policy(source).decide(5000000,source,0,1000000,false,List.of(),idle);
            var scan = new CaSdpsPolicy(POWER,SW,control(),source,.12)
                    .decide(5000000,source,0,1000000,false,List.of(),idle);
            double expectedScanUj = source == H ? (5000000-1000000-25250)/1000.0*.12 : 120.0;
            System.out.printf(Locale.ROOT,"SCAN_PREFIX source=%s actualScanUj=%.3f expectedScanUj=%.3f%n",
                    source,scan.changeCompleteUj-noScan.changeCompleteUj,expectedScanUj);
        }

        // An extra millisecond of LCM tail: compare the same demand at the same end time.
        var l=work(6000000,1000000); var h=work(1000000,300000);
        d=policy(H).decide(5000000,H,0,0,false,List.of(),List.of(candidate(L,l),candidate(H,h)));
        System.out.printf(Locale.ROOT,"SETTLEMENT alignedSavingMinusReserve=%.3f decisionSaving=%.3f reason=%s%n",d.keepCompleteUj-d.changeCompleteUj-d.returnReserveUj,d.netSavingUj,d.reason);

        var cheapH=work(1000000,300000); var costlyH=work(6000000,5000000); var normalL=work(4000000,3000000);
        var uncertainH=new CandidateForecast(H,false,150,100,cheapH,costlyH,cheapH);
        d=policy(L).decide(5000000,L,0,0,false,List.of(),List.of(candidate(L,normalL),uncertainH));
        System.out.printf(Locale.ROOT,"ROBUST netSaving=%.3f robustSaving=%.3f reason=%s%n",d.netSavingUj,d.robustSavingUj,d.reason);

        var ctx=new SimulationContext(new TraceLogger(new PrintStream(new ByteArrayOutputStream())),true,true);
        ctx.trackApActivity(1,H,10000000);
        var switcher=new ApModeSwitch(1,SW,H,new WifiLink(new WirelessPhy(80,7,2,800,34)),new WifiLink(new WirelessPhy(20,7,1,800,34)));
        switcher.requestOnline(L,ApModeController.Policy.CA_SDPS,ctx);
        switcher.startPending(ctx);
        d=policy(H).decide(5000000,H,10000,0,false,List.of(),idle);
        var outcome=switcher.requestOnline(d.targetMode,ApModeController.Policy.CA_SDPS,ctx);
        System.out.printf("ACTIVE_SWITCH reason=%s target=%s projected=%s action=%s%n",d.reason,d.targetMode,switcher.projectedMode(),outcome.action());
        ctx.nextEvent(); switcher.finish(ctx);
        System.out.printf("ACTIVE_SWITCH immediateReverseStarted=%s%n",switcher.startPending(ctx));

        // Same ideal channel, same observations, same history; only flip channelEnabled.
        var observer=new ApTrafficObserver(5000000,.25);
        for(int i=1;i<=20;i++) {
            var p=new Packet(i,1500,0,AccessCategory.BE,1);
            long at=i*10000L;
            observer.enqueue(p,at);observer.start(p,at+1000);observer.deliver(p,at+2000);observer.confirm(p,at+3000);
        }
        var observations=observer.sample(5000000,1000000,100000);
        EnumMap<AccessCategory,ApAnalysisSettings.Requirement> qos=new EnumMap<>(AccessCategory.class);
        EnumMap<AccessCategory,EdcaParameters.AcParameters> acs=new EnumMap<>(AccessCategory.class);
        for(var ac:AccessCategory.values()){qos.put(ac,new ApAnalysisSettings.Requirement(10000000,.95));acs.put(ac,new EdcaParameters.AcParameters(3,15,1023));}
        var profiles=Map.of(L,Map.of(1,new WirelessPhy(20,7,1,800,34)),H,Map.of(1,new WirelessPhy(80,7,2,800,34)));
        var predictor=new ApModePredictor(new ApAnalysisSettings(true,5000000,.25,qos),profiles,POWER,SW,new WifiFrameExchange(16,24),new EdcaParameters(16,9,acs,223019),new WifiRetryPolicy(60,2),new AmpduConfig(8,65535,Set.of()),null);
        var evidence=new Evidence(List.of(),List.of(),0,0,0);
        var on=predictor.predictCaCandidates(5000000,L,observations,(s,c,t)->Optional.empty(),0,0,0,0,false,evidence,true);
        var off=predictor.predictCaCandidates(5000000,L,observations,(s,c,t)->Optional.empty(),0,0,0,0,false,evidence,false);
        System.out.printf(Locale.ROOT,"ABLATION_IDEAL workOn=%.0f workOff=%.0f txOn=%.0f txOff=%.0f%n",on.get(0).expected.workNs,off.get(0).expected.workNs,on.get(0).expected.txNs,off.get(0).expected.txNs);
    }
}
