#!/bin/bash
# Logs Vega eGPU sensors once a second to ~/vega-monitor.log (synced per line).
# Columns: time  macOS-watt  temp_C  core_MHz  mem_MHz  fan_%  activity_%  smu_watt (VegaPPT)
LOG="${1:-$HOME/vega-monitor.log}"
echo "# start $(date '+%F %T')  time macos_w temp_C core_MHz mem_MHz fan_% act_% smu_w" >> "$LOG"
while true; do
  line=$(ioreg -r -c AMDRadeonX5000_AMDVega10GraphicsAccelerator -d 1 -l 2>/dev/null \
    | grep -m1 PerformanceStatistics \
    | perl -ne 'my %v; while(/"([^"]+)"=(\d+)/g){$v{$1}=$2}
        printf "%s %s %s %s %s %s",
          map { $v{$_} // "-" } ("Total Power(W)","Temperature(C)","Core Clock(MHz)",
                                 "Memory Clock(MHz)","Fan Speed(%)","GPU Activity(%)")')
  smu=$(sysctl -n debug.vegappt.power 2>/dev/null || echo -)
  echo "$(date '+%T') $line $smu" >> "$LOG"
  sync
  sleep 1
done
