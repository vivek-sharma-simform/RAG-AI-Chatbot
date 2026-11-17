# scripts/

Helper scripts that are not part of the runtime, for example:

- `download_reports.py`: fetch public annual reports into `data/raw/`
- `generate_negatives.py`: mutate golden positives into false-premise, wrong-year and missing-company cases
- `calibrate_judge.py`: compute judge-vs-human agreement (Cohen's kappa)
- `seed_db.py`: create tables and the read-only DB role
