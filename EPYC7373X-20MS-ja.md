# EPYC 7373Xで周波数要求直後から20 msの実効周波数を記録する

[AMD CPU共通の20 ms測定手順](EPYC-20MS-ja.md)に従ってください。実機の共通ACPI表とCPU構成から測定条件を決めます。読み取り専用の事前確認は次のコマンドで実行できます。

```bash
bash experiment_adapted.sh --trace-20ms-check
```

**予備・本測定は全policyを変更し、全体のBoostを一時無効化します。** 許可された専用時間帯に共通手順2・3の `--allow-global` 付きコマンドを実行してください。2周波数なら2方向、3周波数なら6方向で、予備は各2試行、本測定は各10試行です。実効周波数は各方向の `trace-frequency.png` で確認できます。
