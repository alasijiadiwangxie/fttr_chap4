import sys, json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'tools'))
from ca_sdps_run import summarize_and_pair
from ca_sdps_design import CA_SDPS, FIXED
base=dict(suite='review',scenario='mixed-final-bits',seed=223019,policy=FIXED,power_profile='paper',rf='clear',
          duty_percent=0,rf_intensity='',sfus=1,configured_load_per_ap_mbps=10,input_sha256='same',rf_sha256='same',
          complete_energy_j=5,power_w_per_ap=10,goodput_mbps=1,mean_delay_ms=1,vo_mean_delay_ms=1,p95_delay_ms=1,
          scan_uj=0,switches_completed=0,hcm_pct=0,backlog_window=0,dl_mean_mpdus_per_ppdu=1,
          capacity_requests=0,economical_requests=0,final_success_pct=100,delivered_final=100)
# Same 100 input packets: 90 x 500 B and 10 x 1500 B. One 1500 B loss happens after the observation window.
subject=base|dict(policy=CA_SDPS,complete_energy_j=4,delivered_final=99,final_success_pct=99)
_,pairs=summarize_and_pair([base,subject])
print('FINAL_BITS',json.dumps(dict(valid_saving=pairs[0]['valid_saving_99pct'],packet_retention=99,
      bit_retention=100*(90*500+9*1500)/(90*500+10*1500))))

import csv
rows=list(csv.DictReader((ROOT/'results/ca-sdps/csv/ca-sdps-seeds.csv').open(encoding='utf-8')))
print('ARCHIVE',json.dumps(dict(rows=len(rows),max_drop_pct=max(100-float(r['final_success_pct']) for r in rows),
      rows_with_drops=sum(int(r['dropped_final'])>0 for r in rows))))
