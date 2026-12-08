# V9 execution repair and real refit — 2026-12-08

## Verified outcome

The fixed-parameter LambdaRank refit used 45,062 labeled rows from 12 original scheduled feature dates. Its complete 3,654-stock prediction was created at 2026-12-08 09:41:33 +08:00 from the verified December 7 close snapshot. This is late experimental research, not an 08:50 prediction.

The runner repairs default truncation at 19 artifacts, implicit fallback to an old target date, swallowed preparation failures, missing full ranking persistence, and missing disk-model replay. Seven targeted software regressions passed. A fresh Python process independently reproduced all 3,654 scores and their ordering exactly from the persisted model and CSV.

## Files

- `evidence.zip`: complete ranking JSON, inference feature matrix, model weights, all historical diagnostic results, source, tests, parameters, feature list, data manifest, logs, and independent replay evidence.
- `training_rows.csv.gz`: exact 45,062 training rows, kept separately to preserve the complete reproducible training dataset.
- `model.txt`: directly readable LightGBM weights.
- `training_receipt.json`: actual training time, dates, groups, hashes and Top5.
- `independent_replay.json`: independent input, label, timing and persisted-output verification.
- `bundle_manifest.json`: archive SHA256 and member hashes.
- `historical_diagnostic.json`: fixed-rule rolling diagnostics, with the original four previously seen dates and newly matured December 1 date explicitly distinguished.

For binary files, use GitHub fetch_file with encoding="base64" at this immutable commit, decode the returned base64, then verify SHA256 before extracting. For normal files, use UTF-8. Do not interpret a successful code fetch as training.

## Reproduction

Use Python 3.12, LightGBM 4.6.0, numpy 2.3.5, pandas 2.2.3 and scikit-learn 1.8.0. The executable source is in `research/alpha5d_v9/runner_v2/` in this branch. Fetch the 20 original Actions ZIPs listed in artifact_manifest.json and validate every SHA256. Then run:

```bash
python research/alpha5d_v9/runner_v2/alpha5d_v9_research.py --input-dir INPUT_DIR --manifest research/alpha5d_v9/runner_v2/artifact_manifest.json --output OUTPUT_DIR --phase all --forecast-date 2026-12-08 --run-kind late_research
```

Future runs must append and verify their actual target-date source artifact to a fresh manifest, explicitly pass the target forecast date, and validate the output date. The saved model may be reused for inference when no new mature labels exist; record that no retraining occurred. The historical 2026-12-08 manifest is not a future-date source.

## Predictive validity

Engineering verification passed. Predictive effectiveness did not pass. Five historical rolling diagnostics give V9 mean proxy return -3.8304% versus V8 +0.6072%; the newly matured December 1 diagnostic gives V9 -13.1910% versus V8 -1.3776%. These use same-vintage adjusted-close proxies, not certified total return or realized trading profit. Original four dates were previously seen. No future performance of this new checkpoint is available.

The 20 snapshots contain 75,028 eligible stock-date observations. Mature proxy labels total 60,348 with 35 missing; the 12 training-date groups contain 29 missing labels, disclosed separately. Corporate-action validation remains incomplete. Original frozen eligibility is preserved in every evaluation.

## Publication and time

Model scores are uncalibrated relative ranking outputs, not rise probabilities or V8 scores out of 100. Model inference used the morning price features; later risk review cannot change those scores. Existing V8 08:50 records are immutable. This training archive is not itself a publication: use its separate late experimental cohort/publication and actual publication time. Replays with the same prediction date, model hash and input hash do not add independent forecast samples. Public market research only.


## Large training file access

The complete gzip is stored for normal Git downloads. If the connector cannot return the complete 7.96 MB file, read `training_parts/manifest.json`, fetch its nine smaller binary parts with base64 encoding, concatenate decoded bytes in index order and verify the full SHA256. This preserves the exact training rows; it is not a lossy summary.
