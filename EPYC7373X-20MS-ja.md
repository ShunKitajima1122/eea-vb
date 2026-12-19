# EPYC 7373Xで周波数要求直後から20 msの実効周波数を記録する

[EPYC 9175F・7373X・7443P共通の20 ms測定手順](EPYC-20MS-ja.md)で、手順1の機種選択に次の行を使います。

```bash
runner=(bash experiment_adapted.sh --epyc7373x)
```

**予備・本測定は全16 policyを変更し、全体のBoostを一時無効化します。** 許可された専用時間帯に共通手順2・3の `--allow-global` 付きコマンドを実行してください。3周波数・6方向で予備は各2試行、本測定は各10試行です。実効周波数は各方向の `trace-frequency.png` で確認できます。
