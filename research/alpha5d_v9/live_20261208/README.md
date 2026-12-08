# V9 fixed refit — 2026-12-08

This is a real experimental LambdaRank checkpoint, not a validated profitability claim.
The full training matrix contains public market features and adjusted-close proxy labels only.
No private holdings, costs, account balances or trading credentials are included.

## Contents

- model.txt / training_receipt.json / training_summary.json: model and exact provenance.
- ranking.json / ranking.csv: all 3654 eligible securities and their actual V9 scores.
- training_data.csv.gz: all 45062 training rows in date-group order, including labels and grades.
- label_ledger.json: all dates, eligibility, source vintages and explicit missing labels.
- independent_validation.json: 149 passed checks, including independent label row reconstruction.
- checkpoint_reproducibility.json: replay fit from saved matrix produces byte-identical model.
- cohort.json / publication.json / report.md: separate late research records and report.
- top5_evidence.json / top20_context.json / market_audit.json / sector_audit.json: source evidence.
- artifact_manifest_20261208.json: original 20 Actions evidence archives and SHA256 values.

## Reproduce predictions

Install requirements_runtime.txt under Python version recorded in training_receipt.json.
Use the root v9_infer.py and the v9_prepared folder in reproduction_bundle.zip, supplying
--prepared, --predict-key, --model, --output, --model-version, --cutoff,
--expected-model-hash and --training-receipt. Use a new output directory each time.
A reused checkpoint inference is not retraining. A pre-08:50 inference is not yet a publication.

## Reproduce fitted checkpoint

Run root v9_replay_checkpoint.py with --run-dir v9_run_20261208 --prepared v9_prepared.
It reads the preserved training matrix with round-trip float parsing and the registered
parameters, verifies date-group sizes, fits once and compares every saved prediction.
This replay is only a reproducibility check, not another research iteration or holdout test.

## Rebuild features from raw source

Download every exact Actions ZIP identified in artifact_manifest_20261208.json, naming it
alpha5d-evidence-<key>.zip. Their hashes were verified in this run. Run the original
v9_source/alpha5d_v9_research.py with --phase prepare --stop 20 and that manifest.
Then run root v9_refit_20261208.py with the prepared data and the original preregistration.
The original raw archives are not duplicated in this bundle; the training matrix, model,
current prediction features, code and all results are preserved here.

## Limitations

Twelve dates are not 45062 independent market regimes. Corporate-action certified total
returns remain incomplete. Training excludes 29 explicitly missing proxy labels, so rank
grades are among observed labels. Old four folds are already-seen overlapping diagnostics.
The new cohort starts only at its actual late publication; earlier moves are not predictive
performance. No order execution or fills are asserted.
