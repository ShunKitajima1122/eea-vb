# EPYC 7373Xで周波数要求直後から20 msの実効周波数を記録する

手順書を[EPYC 9175F・7373X共通の20 ms測定手順](EPYC-20MS-ja.md)に統合しました。手順1で次の行を選び、同じBashで手順2・3へ進んでください。

```bash
runner=(bash experiment_adapted.sh --epyc7373x)
```

変更はCPU2の単独policyだけです。他CPUとBoostを維持し、予備測定は各方向2試行、本測定は各方向10試行です。実効周波数は `trace-frequency.png` で確認できます。
