import sys,os,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'tools'))
from verify_d1_mode_control import configuration
from verify_c1_ap_observation import write_properties
work=ROOT/'target/ca-review-261129'
base=configuration(223019,'ca-sdps',15000)
base.update({
  'sfu.1.wifi.ap.mode':'HCM','packet.arrival.us':'0',
  'wifi.ap.energy.lcm.idle.w':'6.96','wifi.ap.energy.lcm.tx.w':'12.96','wifi.ap.energy.lcm.rx.w':'7.92',
  'wifi.ap.energy.hcm.idle.w':'7.92','wifi.ap.energy.hcm.tx.w':'15.00','wifi.ap.energy.hcm.rx.w':'12.00',
  'wifi.channel.observation.enabled':'true','wifi.channel.passive.enabled':'true',
  'wifi.phy.per.enabled':'true','wifi.phy.per.seed':'223019','wifi.phy.per.source':'REVIEW',
  'wifi.phy.per.curves':'7,-12,1;7,10,0.5;7,30,0','wifi.phy.per.frequency.model':'subchannel-blocks',
  'wifi.channel.truth':';'.join(f'1,1,{s},0,30,-1,false,-95' for s in range(4)),
  'wifi.channel.interference.enabled':'true','wifi.channel.interference.cca.threshold.dbm':'-82',
  'wifi.channel.interference.timeline':'1,0,4990,9990,-74,-81',
})
cfg=work/'cross-boundary.properties';write_properties(cfg,base)
proc=subprocess.run([str(Path(os.environ['JAVA_HOME'])/'bin/java.exe'),'-cp',str(ROOT/'target/classes'),'edu.suda.fttr.App',str(cfg)],capture_output=True)
log=proc.stdout.decode('utf-8',errors='replace');(work/'cross-boundary.log').write_text(log,encoding='utf-8')
print('EXIT',proc.returncode)
print(proc.stderr.decode('utf-8',errors='replace'))
for line in log.splitlines():
  if 'event=WIFI_AP_CA_DECISION ' in line or 'event=WIFI_AP_SWITCH_' in line:print(line)

base['wifi.ap.control.ewma.alpha']='1'
write_properties(work/'alpha.properties',base)
