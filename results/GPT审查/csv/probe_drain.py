import sys,os,subprocess
from pathlib import Path
from decimal import Decimal
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT/'tools'))
from verify_d1_mode_control import configuration,audit_switches
from verify_c1_ap_observation import write_properties,time_ns
from verify_c2b1_sinr_per import parse_trace
from verify_c_phase import events
from ca_sdps_run import account_energy
work=ROOT/'target/ca-review-261129'
settings=configuration(223019,'always-lcm',500)
settings.update({'sfu.1.wifi.ap.mode':'LCM','packet.arrival.us':','.join(['0']*24),
                 'wifi.mac.edca.BE.cwmin':'0',
                 'wifi.ap.energy.lcm.idle.w':'6.96','wifi.ap.energy.lcm.tx.w':'12.96','wifi.ap.energy.lcm.rx.w':'7.92',
                 'wifi.ap.energy.hcm.idle.w':'7.92','wifi.ap.energy.hcm.tx.w':'15.00','wifi.ap.energy.hcm.rx.w':'12.00'})
def run(name,window):
  settings['wifi.ap.activity.window.us']=str(window);cfg=work/(name+'.properties');write_properties(cfg,settings)
  p=subprocess.run([str(Path(os.environ['JAVA_HOME'])/'bin/java.exe'),'-cp',str(ROOT/'target/classes'),'edu.suda.fttr.App',str(cfg)],capture_output=True,check=True)
  raw=p.stdout.decode('utf-8');(work/(name+'.log')).write_text(raw,encoding='utf-8');return parse_trace(raw)
short=run('drain-short',500);full=run('drain-full',10000)
drained=max(500000,*[time_ns(r) for r in events(short,'DELIVERED')],*[time_ns(r) for r in events(short,'WIFI_AP_ACTIVITY_CHANGE')])
settings['wifi.ap.activity.window.us']='500'
total=account_energy('review',short,{'1':'LCM'},500000,drained,{'1':[]},settings,'paper')
from run_b4_ap_switch import trace_durations,watts_times_ns,STATES
full_rows=[r for r in events(full,'WIFI_AP_ACTIVITY_CHANGE') if time_ns(r)<=drained]
duration=trace_durations(full_rows,1,'LCM',drained,[])
correct=sum(watts_times_ns(Decimal(w),duration['LCM'][i]) for i,w in enumerate(('6.96','12.96','7.92')))
print('DRAIN',dict(clipped_activity_last_ns=max(time_ns(r) for r in events(short,'WIFI_AP_ACTIVITY_CHANGE')),
    settlement_used_ns=drained,last_ack_ns=max(time_ns(r) for r in events(full,'WIFI_ACK_END')+events(full,'WIFI_AMPDU_BA_END')),
    reported_complete_uj=str(total['complete_uj']),correct_at_same_end_uj=str(correct),
    overestimate_pct=str(100*(total['complete_uj']-correct)/correct)))
