# EPYC 9175Fで周波数要求直後から20 msの実行性能を記録する

手順書を[EPYC 9175F・7373X共通の20 ms測定手順](EPYC-20MS-ja.md)に統合しました。手順1で次の行を選び、同じBashで手順2・3へ進んでください。

```bash
runner=(bash experiment_adapted.sh --epyc9175f --allow-global)
```

**予備確認・本測定は全16 policyを変更し、全体のBoostを一時無効化します。** 許可された専用時間帯に実行してください。実効周波数は `trace-cycles.png` で確認できます。
