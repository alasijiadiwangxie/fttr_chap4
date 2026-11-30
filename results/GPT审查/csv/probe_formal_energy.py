import sys,os,subprocess,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3];sys.path.insert(0,str(ROOT/'tools'))
from ca_sdps_design import build_scenarios,packet_fixture,interference_pulses,build_properties,FIXED,CA_SDPS
from verify_c1_ap_observation import write_properties,time_ns
from verify_c2b1_sinr_per import parse_trace
from verify_c_phase import events
from verify_d1_mode_control import audit_switches
from ca_sdps_run import account_energy
work=ROOT/'target/ca-review-261129'
java=Path(os.environ['JAVA_HOME'])/'bin/java.exe';javac=java.with_name('javac.exe')
source=(ROOT/'src/main/java/edu/suda/fttr/entity/ApActivity.java').read_text(encoding='utf-8')
old='if (state == previous || (fixedObservationEndNs >= 0 && timeNs >= fixedObservationEndNs)) {'
assert source.count(old)==1
source=source.replace(old,'if (state == previous) {')
copy=work/'unclipped-src/ApActivity.java';copy.parent.mkdir(exist_ok=True);copy.write_text(source,encoding='utf-8')
classes=work/'unclipped-classes'
subprocess.run([str(javac),'-encoding','UTF-8','-cp',str(ROOT/'target/classes'),'-d',str(classes),str(copy),str(ROOT/'tools/java/CaTrace.java')],check=True)
scenario=next(s for s in build_scenarios('02-interference') if s.name=='duty-primary-024-50')
seed=223019
for pol in (FIXED,CA_SDPS):
  settings=build_properties(scenario,seed,pol,packet_fixture(scenario,seed),interference_pulses(scenario,seed))
  cfg=work/(pol+'-formal.properties');write_properties(cfg,settings)
  paths=[]
  for kind,cp in [('original',os.pathsep.join((str(ROOT/'target/classes'),str(classes)))),('unclipped',os.pathsep.join((str(classes),str(ROOT/'target/classes'))))]:
    out=work/(pol+'-'+kind+'.log');subprocess.run([str(java),'-cp',cp,'CaTrace',str(cfg),str(out)],check=True);paths.append(out)
  orig,unclip=[parse_trace(p.read_text(encoding='utf-8')) for p in paths]
  def end(rows):return max(scenario.window_us*1000,*[time_ns(r) for r in rows if r.get('event') in ('DELIVERED','WIFI_RETRY_LIMIT_DROP','WIFI_COLLISION_DROP','WIFI_AP_ACTIVITY_CHANGE')])
  assert [(r['packet_id'],time_ns(r)) for r in events(orig,'DELIVERED')]==[(r['packet_id'],time_ns(r)) for r in events(unclip,'DELIVERED')]
  ns=scenario.window_us*1000
  def energy(rows,at):return account_energy('review',rows,{'1':'LCM'},ns,at,audit_switches('review',rows,settings,ns),settings,'paper')['complete_uj']
  reported=energy(orig,end(orig));correct_same_end=energy(unclip,end(orig));correct_full_end=energy(unclip,end(unclip))
  print('FORMAL_ENERGY',json.dumps(dict(scenario=scenario.name,seed=seed,policy=pol,reported_j=float(reported)/1e6,
    correct_same_end_j=float(correct_same_end)/1e6,correct_full_end_j=float(correct_full_end)/1e6,
    original_end_ns=end(orig),actual_end_ns=end(unclip),last_original_activity_ns=max(time_ns(r) for r in events(orig,'WIFI_AP_ACTIVITY_CHANGE')))),flush=True)
