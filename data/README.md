# data/

Local data only. `raw/` and `processed/` are gitignored.

| Folder | Contents |
| --- | --- |
| `raw/` | Downloaded annual-report PDFs and transcripts, named `<company>_<doc>_<fiscal-year>.pdf` |
| `processed/` | Parsed intermediate output (JSON, parquet) |
| `test_corpus/` | **Test fixtures only:** poisoned and contradictory PDFs for negative tests. Never ingest them into staging or production. |
