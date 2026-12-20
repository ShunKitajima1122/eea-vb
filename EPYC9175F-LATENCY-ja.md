# EPYC 9175Fで遷移遅延を測る

[AMD CPU共通の周波数遷移遅延測定手順](EPYC-LATENCY-ja.md)に従ってください。CPU2から機種を自動判定します。読み取り専用の事前確認は次のコマンドで実行できます。

```bash
bash experiment_adapted.sh --latency-only-check
```

**予備・本測定とも全policy（SMT無効時16、有効時32）を変更し、全体のBoostを一時無効化します。** 許可された専用時間帯に限り実行してください。読み取り専用の `--latency-only-check` では `--allow-global` を省略できます。
