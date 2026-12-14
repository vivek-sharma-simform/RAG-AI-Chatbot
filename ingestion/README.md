# ingestion/

Offline pipeline that turns annual-report PDFs into searchable data. Runs on demand and as a GitHub Actions cron job.

```
data/raw/*.pdf -> parsers/ (Docling) -> chunking/ -> embed -> loaders/
                                                         ├── text chunks -> Qdrant (vectors + metadata)
                                                         └── tables      -> Postgres (structured rows)
```

| Folder | Responsibility |
| --- | --- |
| `parsers/` | Layout-aware PDF parsing with Docling; separate text sections from tables |
| `chunking/` | Fixed, recursive, semantic and parent-document strategies (compare them with evals) |
| `loaders/` | Write chunks to Qdrant and tables to Postgres |

## Step 1: parse (built)

`ingestion/parsers/pdf_parser.py` turns each PDF in `data/raw/` into `data/processed/<name>.json`, a Docling document holding text, headings and tables with their page numbers. A PDF whose JSON file already exists is skipped; `--force` parses it again.

Run these from the repo root:

```bash
uv run python -m ingestion.parsers.pdf_parser                              # all PDFs
uv run python -m ingestion.parsers.pdf_parser --company tcs --fy fy2025    # one report
uv run python -m ingestion.parsers.pdf_parser --company ofss --pages 1-10 --out-dir /tmp/trial   # quick trial
```

Point `--pages` trials at a separate `--out-dir`. A partial file in `data/processed/` would otherwise be skipped by the full run.

Parsing takes about 1-2 s per page on CPU, so all 30 reports (11,241 pages) take roughly 4-8 hours. Run it once (overnight works) and re-run it if it stops; finished reports are skipped. The next steps read the results with `load_parsed("<name>")`.

## Step 2: clean and tag sections (built)

`ingestion/cleaning/clean_pages.py` reads each `data/processed/<name>.json` and writes `data/interim/<name>.jsonl`, one block per line:

```json
{"doc": "tcs_annual-report_fy2025", "company": "tcs", "fiscal_year": "FY2025",
 "page": 87, "section": "mdna", "kind": "text", "text": "Revenue grew ..."}
```

- `kind`: `heading`, `text`, `list`, `caption`, `footnote` or `table` (tables as markdown).
- `section`: `intro`, `notice`, `board_report`, `mdna`, `governance`, `brsr`, `fin_standalone` or `fin_consolidated`.
- `page` is the PDF page, which is what citations point to.

It drops the stock-exchange cover letter, page numbers, repeated CIN and "For the year ended" lines, and garbled text. A section starts at a heading that names it and carries forward until the next one, using the rules in "Known report quirks" below.

```bash
uv run python -m ingestion.cleaning.clean_pages                             # all reports
uv run python -m ingestion.cleaning.clean_pages --company tcs --fy fy2025   # one report
```

Each report takes about a minute, mostly loading the Docling JSON. Reports already cleaned are skipped; `--force` cleans them again, for example after changing a rule.

## Step 3: chunk (built)

`ingestion/chunking/chunker.py` reads each `data/interim/<name>.jsonl` and writes `data/chunks/<name>.jsonl`, one chunk per line, ready to embed:

```json
{"id": "f46fe088-...", "doc": "tcs_annual-report_fy2025", "company": "tcs", "fiscal_year": "FY2025",
 "section": "mdna", "heading": "Overview of the Industry", "kind": "text",
 "page_start": 82, "page_end": 82, "tokens": 273,
 "text": "TCS FY2025 | Management Discussion and Analysis | Overview of the Industry\nThe year 2024 began ..."}
```

- **Text:** blocks are packed in reading order to about 350 tokens. A section change always starts a new chunk; a heading does too once the chunk has 100 tokens (minor headings stay inline). A short last block is repeated at the start of the next chunk.
- **Tables:** one table per chunk. Docling's padding is removed first (its `|-------|` separator rows cost one token per dash), and a table over 480 tokens is split by rows, repeating its header row.
- **Context line:** every chunk starts with `<Company> <FY> | <Section> | <Heading>`, so a paragraph that never names the company still matches "Infosys risks".
- **Stable IDs:** a UUID made from the document, the chunk's position and its text. Rerunning gives the same IDs, so loading into Qdrant overwrites points instead of duplicating them.
- Tokens are counted with the `BAAI/bge-small-en-v1.5` tokenizer (downloaded on first run), the model that embeds the chunks in step 5. It reads at most 512 tokens.

```bash
uv run python -m ingestion.chunking.chunker                             # all reports
uv run python -m ingestion.chunking.chunker --company tcs --fy fy2025   # one report
```

All 30 reports take under a minute: about 47,000 chunks (30k text, 18k table), median 195 tokens. About 0.5% are over 512 tokens, all tables with a single huge row; the model truncates those.

## Step 4a: tables into Postgres (built)

`ingestion/loaders/tables_to_postgres.py` loads every table from `data/interim/` into Postgres, so the agent can take numbers from SQL instead of from model memory.

| Table | One row per | Key columns |
| --- | --- | --- |
| `report_tables` | table | `doc`, `company`, `fiscal_year`, `section`, `page`, `heading`, `unit`, `markdown` |
| `table_cells` | number in a table | `company`, `fiscal_year`, `section`, `page`, `row_label`, `column_label`, `period`, `value`, `value_text`, `is_percent`, `unit` |

- **Numbers:** `2,55,324` becomes 255324, `(1,234)` becomes -1234, and `13.3%` is stored with `is_percent`. Dashes, blanks and text cells are skipped, and so is the "Note" column.
- **Row label:** the first cell with words in it, skipping enumerators like `I`, `(a)` and `1.` (HCLTech and Tech Mahindra put roman numerals in the first column).
- **Period:** the fiscal year a column is about, read from its header (`Year ended March 31, 2025`, `As at 31 March 2024`, `FY 2024-25`, `FY25` all work). If the header names only one year, every column gets it. About 57% of numbers get a period; the rest sit under headers like "Total" or "India".
- **Unit:** taken from the table's header row, its heading or a short line just above it (`(₹ crore)`). Otherwise financial-statement tables get the report's main unit. Values are stored as printed, never converted. Percentages have no unit, and per-share rows (EPS) carry the table's unit even though they are in ₹; step 4b fixes that for the headline metrics.
- **Idempotent:** each report is replaced in one transaction (delete, then insert). A report already loaded is skipped; `--force` reloads it.

```bash
docker compose -f infra/docker/docker-compose.yml up -d                     # Postgres on port 5433
uv run python -m ingestion.loaders.tables_to_postgres                       # all reports
uv run python -m ingestion.loaders.tables_to_postgres --company tcs --fy fy2025 --force
```

All 30 reports load in about 10 seconds: 13,604 tables and 212,538 numbers. For example, as the agent's read-only user:

```sql
SELECT page, period, value, unit FROM table_cells
WHERE company = 'tcs' AND fiscal_year = 'FY2025' AND section = 'fin_consolidated'
  AND row_label ILIKE 'revenue from operations%';   -- p182: FY2025 255324 crore, FY2024 240893 crore
```

## Step 4b: headline metrics (built)

`ingestion/loaders/financial_metrics.py` reads `table_cells` and writes `financial_metrics`: 12 headline numbers per company, fiscal year and basis (`standalone` or `consolidated`), each with the page it came from. This is what the SQL tool should query for "What was TCS revenue in FY2024?".

Metrics: `revenue_from_operations`, `other_income`, `total_income`, `employee_benefits_expense`, `finance_costs`, `depreciation_amortisation`, `total_expenses`, `profit_before_tax`, `tax_expense`, `net_profit`, `eps_basic`, `eps_diluted`. Amounts are in the report's unit (`crore` or `million`); EPS is in `rupees`.

- **Finding the statement:** in each financial section, the earliest table holding most of revenue, total income, total expenses, profit before tax and profit for the year. The table on the next page is read too, because the statement often continues there (EPS usually does).
- **Reading rows:** the first row whose label matches a metric wins. Rows saying "continuing" or "discontinued" are skipped (we want totals), and so are "As at" columns, which belong to a balance sheet printed beside the P&L. For EPS the *last* match in its table wins, since a split EPS block ends with the total, and values over 5,000 are skipped (Wipro labels the share count "Basic" too). TCS's single "Basic and diluted" row fills both.
- **Two values per year:** each report gives its own year and the prior year (`comparative = true`). The run prints every year where they differ by more than rounding. Of 55 such cases, all checked so far are real restatements: Wipro's 1:1 bonus issue and Coforge's stock split (EPS), mergers (Tech Mahindra FY2024, Wipro FY2025 and Coforge FY2025 standalone), Coforge's discontinued operations and Persistent's restated FY2025. For "as reported" figures use `NOT comparative`.
- **Idempotent:** every run rebuilds the whole table in one transaction.

```bash
uv run python -m ingestion.loaders.financial_metrics --dry-run   # print counts and disagreements only
uv run python -m ingestion.loaders.financial_metrics
```

```sql
SELECT value, unit, doc, page FROM financial_metrics
WHERE company = 'tcs' AND fiscal_year = 'FY2025' AND basis = 'consolidated'
  AND metric = 'revenue_from_operations' AND NOT comparative;   -- 255324 crore, p182
```

Coverage: 1,226 values. 54 of the 60 report-and-basis pairs have their own year; 34 have all 12 metrics. Spot checks against published results (TCS, Infosys, HCLTech, Wipro, Tech Mahindra, Persistent, LTIMindtree, Mphasis, OFSS, Coforge revenue and profit) all match. Known gaps:

| Gap | Cause |
| --- | --- |
| HCLTech FY2024 (both bases) | Scrambled font in the PDF (see the quirks below); the standalone one is only partly read |
| Wipro FY2026 consolidated | Not found under `fin_consolidated`; that section holds the BRSR tables instead (a step 2 tagging gap) |
| OFSS FY2025 consolidated (own year) | Docling merged the Notes column with both year columns, so the current year can't be dated |
| LTIMindtree FY2025, Coforge FY2025 and Mphasis FY2025 consolidated revenue | Revenue row merged into the table header |
| Tax expense for Infosys and LTIMindtree | They print only current and deferred tax, no total row |

## Step 5: chunks into Qdrant (built)

`ingestion/loaders/chunks_to_qdrant.py` embeds every chunk in `data/chunks/` and upserts it into the Qdrant collection `report_chunks`, one point per chunk, using the chunk's stable ID.

- **Two vectors per point**, for hybrid search:
  - `dense`: `BAAI/bge-small-en-v1.5` (384 dimensions, cosine). Finds passages by meaning. Queries get bge's "Represent this sentence for searching relevant passages: " prefix; passages don't.
  - `bm25`: word counts from fastembed's `Qdrant/bm25` (stemmed, stop words removed). Qdrant applies IDF at query time. Finds exact words such as "attrition" or "FY2025" that the dense model blurs.
- **Payload:** the chunk's text and metadata (`doc`, `company`, `fiscal_year`, `section`, `heading`, `kind`, `page_start`, `page_end`) plus `doc_hash`. `doc`, `company`, `fiscal_year`, `section` and `kind` are indexed for filtering.
- **Idempotent:** `doc_hash` is the SHA-256 of the report's chunk file. A report whose points already carry that hash is skipped; otherwise its old points are deleted and the new ones written. `--force` reloads.
- **Search:** the top 20 by each vector (same filters on both) are fused with reciprocal rank fusion (RRF). There is no reranker yet; that comes with the agent's retrieval node.

```bash
docker compose -f infra/docker/docker-compose.yml up -d                     # Qdrant on port 6333
uv run python -m ingestion.loaders.chunks_to_qdrant                         # all reports
uv run python -m ingestion.loaders.chunks_to_qdrant --company tcs --fy fy2025 --force
uv run python -m ingestion.loaders.chunks_to_qdrant --query "employee attrition" --company tcs --fy fy2025
```

There is no embedding code: each vector is passed as a `models.Document` (text plus model name) and qdrant-client embeds it locally with fastembed, on upsert and on search alike. Embedding runs on the CPU at about 7 chunks a second. The first full load took about 1¾ hours and wrote 47,326 points, one per chunk. Each report is saved as it finishes, so an interrupted run picks up where it stopped.

## Step 6: one command for the whole pipeline (built)

`ingestion/run.py` runs steps 1 to 5 for every PDF in `data/raw/` and redoes only what changed:

| Step | Reruns when |
| --- | --- |
| parse, clean, chunk | the output file is missing or older than its input (a replaced PDF flows all the way through) |
| tables and metrics into Postgres | every run: about 10 seconds, and each report is replaced, never added |
| chunks into Qdrant | the chunk file's SHA-256 differs from the `doc_hash` on the report's points |

After changing a step's code, `--from <step>` redoes that step and the ones after it. With `--from chunk`, Qdrant still re-embeds only reports whose chunks actually changed; `--from load` re-embeds everything.

```bash
uv run python -m ingestion.run                              # all reports, only what changed
uv run python -m ingestion.run --company tcs --fy fy2025    # one report
uv run python -m ingestion.run --from clean                 # e.g. after fixing the cleaner
```

With nothing changed, one report takes about 20 seconds (mostly loading the models). Rerunning adds no duplicates: TCS FY2025 still has 1,337 points for its 1,337 chunks, and Postgres still holds 13,604 tables, 212,538 numbers and 1,226 metrics.

## Known report quirks

Found by surveying all 30 parsed reports (Dec 2026). Step 2 (cleaning and section tagging) and Step 4 (tables) must handle these.

**Running page headers are not a reliable section signal everywhere.**

| Reports | What the page headers contain | Impact |
| --- | --- | --- |
| HCLTech (all years) | Headers on about 1% of pages | Use `section_header` items instead |
| OFSS (all years) | Headers on 2-4% of pages | Same |
| Infosys (all years) | Headers on about 30% of pages, many just the report title | Partly usable; needs a fallback |
| Mphasis (all years) | Every header is a `DocuSign Envelope ID: ...` string | Filter it out as junk |
| Wipro FY2024, FY2025 | The whole navigation bar on every page ("Risk Management", "Performance and Outlook", ...) | Naive keyword matching tags every page as `risk`; drop text that repeats on most pages |
| Coforge FY2025/26, TCS FY2026, Tech Mahindra | Broad tabs only ("Statutory Reports", "Financial Statements") | Coarse sections only; refine with `section_header` items |
| TCS FY2024/25, Persistent, LTIMindtree | Specific section names | Usable directly |

**`section_header` items work in every report, HCLTech and OFSS included, but naive use is noisy.** A simulation that tagged each page with its first matching `section_header` and carried it forward found sensible boundaries for the main sections (Board's report, MD&A, corporate governance, BRSR, standalone and consolidated financials, notice), plus these failure modes:

| Failure | Example | Rule that fixes it |
| --- | --- | --- |
| Contents pages list every section | TCS FY2025 p6 got tagged as consolidated financials | Never switch section on a "Contents" page |
| "Risk" and "auditor" headings appear inside other sections | "Financial risk management" notes flip Infosys financials to `risk` for 40 pages; the auditor's report flips back and forth with each statement | Don't use `risk` or `auditor` as section triggers; the auditor's report belongs to the financial statements it precedes |
| Carry-forward runs past the end of a front-loaded AGM notice | HCLTech FY2024 tagged pages 1-81 `notice`, but the notice ends around p22 | The first "Contents" page after page 1 starts the main report: reset to `intro` there |
| Financial titles mentioned elsewhere | AGM notice item "1. Adoption of Audited Standalone Financial Statements" tagged Tech Mahindra FY2024 p2-149 as financials | A financial section starts only at a heading that begins with the title (optionally after "Notes ..." or "Report on the Audit of the ..."). Repeated "Notes to the ... Financial Statements" headings keep the section on track |

Where the main report's contents page is: HCLTech p23/53/25 (FY2024/25/26), Tech Mahindra p44/43/31, Mphasis p22/18/23, Wipro p23/2/15, Infosys p9, OFSS p6, the rest p2-6. Coforge and Mphasis have a second contents page inside the BRSR (Coforge p58-94, Mphasis p245-265); skip it too.

**Stock-exchange cover letters and the AGM notice.** The NSE/BSE cover letter is page 1 only (pages 1-2 for Mphasis). Wipro FY2025 and Persistent FY2025 came from company websites and have no cover letter, so detect it by content ("Dear Sir/Madam", "Scrip Code", "Listing Department"), never by skipping page 1 blindly. The AGM notice comes either at the front, between the cover letter and the contents page (HCLTech, Tech Mahindra, Mphasis, Wipro, TCS), or at the end (Infosys, Coforge, OFSS, LTIMindtree). Tag it `notice` either way.

**Noise in the body text that Docling did not mark as header or footer.**

- Lines repeated on many pages: `Coforge Limited (CIN: ...)` on about 100 pages, `For the year ended March 31, 2025` on about 200 Tech Mahindra pages, and `Notes to the Consolidated Financial Statements` on up to 170 Wipro pages. Drop the CIN line. The "Notes to ..." lines are a useful section signal, so read them before dropping.
- Unit lines repeated over tables: `(Amounts in ₹ million)` (OFSS), `(All amounts in INR Mn ...)` (Coforge), `(H crore)` (TCS FY2026, a mis-extracted ₹), `(D in Million)` and `(I in Million)` (LTIMindtree, also mis-extracted ₹). Keep them for Step 4's units.
- Tiny items (under 3 characters, or digits only) number 40-460 per report and are mostly page numbers. Drop them.

**Other quirks.**

- Wipro FY2026 has three sets of financial statements: Ind AS consolidated, Ind AS standalone and IFRS consolidated. Tag the accounting standard as well as standalone vs consolidated.
- Mphasis FY2024 page 244 is a Kannada newspaper notice whose text extracts as garbled characters (`¨ÉAUÀ¼ÀÆgÀÄ`). Drop it.
- HCLTech FY2024's financial statements (pages 201-382) use a font with every character shifted by 29 code points: `)LQDQFLDO OLDELOLWLHV` is "Financial liabilities". Numbers are intact but many labels are scrambled. No other report has this. Not fixed yet; the fix belongs in step 2 (shift a word back when the result is a word seen in the other reports).
- Units differ: TCS, Infosys and HCLTech report in ₹ crore; Wipro, Tech Mahindra, LTIMindtree, Persistent, Coforge (`Mn`), Mphasis and OFSS in ₹ million. Most tables don't state the unit themselves (it is in a line above or in the page header), so step 4 falls back to the report's main unit.
- LTIMindtree is renamed LTM in later filings (the NSE symbol `LTM`); keep the slug `ltimindtree`.

## Rules

- **Idempotent:** hash each document; skip hashes already loaded. Re-running must add zero duplicates.
- **Metadata on every chunk:** `company`, `fiscal_year`, `section`, `page`, `doc_hash`, `source_url`.
- **Admin-only:** end users never upload documents, which keeps the corpus trusted.
- Never ingest `data/test_corpus/` (poisoned fixtures) into a real environment.
