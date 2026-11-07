#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
[[ $# == 3 ]]||{ echo 'Usage: analyze_ftalat.sh RAW_FILE TSC_TICKS_PER_US EXISTING_OUT_DIR' >&2;exit 1; }
raw=$1 ticks=$2 out=$3
[[ -d $out && $ticks =~ ^[0-9]+([.][0-9]+)?$ ]]||exit 1
awk -v t="$ticks" 'BEGIN{exit !(t>0)}'||exit 1
# Keep both interpretations explicit. Author notebook uses shift(-1)>0.
awk -v t="$ticks" '
$1~/^[0-9]+$/ && $2~/^[0-9]+$/ && $3~/^[0-9]+$/ && NF==3 {n++;long[n]=$1;stamp[n]=$2;short[n]=$3}
END {
 if(!n)exit 1
 print "trial,long_us,timestamp_us,short_us,raw_valid,author_filter,paper_next_filter"
 for(i=1;i<=n;i++) {
  valid=long[i]>0 && short[i]>0
  author=valid && i<n && short[i+1]>0
  paper=valid && (i==1 || short[i-1]>0)
  printf "%d,%.9f,%.9f,%.9f,%d,%d,%d\n",i-1,long[i]/t,stamp[i]/t,short[i]/t,valid,author,paper
 }
}' "$raw" > "$out/converted.csv"
awk -F, 'NR>1 {
 attempts++
 for(j=5;j<=7;j++)if($j==1){kept[j]++;sum[j]+=$4;if(kept[j]==1||$4<min[j])min[j]=$4;if(kept[j]==1||$4>max[j])max[j]=$4}
}
END{
 print "filter,completed_rows,accepted,min_us,mean_us,max_us"
 names[5]="raw_valid";names[6]="author_shift_minus_1";names[7]="paper_invalid_and_next"
 for(j=5;j<=7;j++)if(kept[j])printf "%s,%d,%d,%.9f,%.9f,%.9f\n",names[j],attempts,kept[j],min[j],sum[j]/kept[j],max[j];
 else printf "%s,%d,0,,,\n",names[j],attempts
}' "$out/converted.csv" > "$out/summary.csv"
{ echo 'bin_start_us,bin_end_us,count';awk -F, 'NR>1&&$6==1{bins[int($4/25)*25]++}END{for(b in bins)printf "%d,%d,%d\n",b,b+25,bins[b]}' "$out/converted.csv"|sort -t, -k1,1n; } > "$out/histogram-25us.csv"
{ echo 'bin_start_us,bin_end_us,count';awk -F, 'NR>1&&$7==1{bins[int($4/25)*25]++}END{for(b in bins)printf "%d,%d,%d\n",b,b+25,bins[b]}' "$out/converted.csv"|sort -t, -k1,1n; } > "$out/histogram-paper-25us.csv"
awk -F, '$1=="author_shift_minus_1" {found=1;if($3<1)exit 1} END{if(!found)exit 1}' "$out/summary.csv" || {
 echo 'No samples passed the author filter; results are NOT a successful latency measurement.' >&2;exit 1;
}
