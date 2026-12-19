# EPYC 7373Xで遷移遅延を測る

手順を[AMD CPU共通の周波数遷移遅延実験](EPYC-LATENCY-ja.md)に統合しました。手順1で次の行を選び、同じBashで事前確認・予備測定・本測定を進めてください。

```bash
runner=(bash experiment_adapted.sh --epyc7373x --allow-global)
```

**予備・本測定とも全policy（SMT無効時16、有効時32）を変更し、全体のBoostを一時無効化します。** 許可された専用時間帯に限り実行してください。読み取り専用の `--latency-only-check` では `--allow-global` を省略できます。
