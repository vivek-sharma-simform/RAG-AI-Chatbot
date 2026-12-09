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
- Mphasis FY2024 page 244 is a Kannada newspaper notice whose text extracts as garbled characters (`¨ÉAUÀ¼ÀÆgÀÄ`). It is the only garbled page in the corpus. Drop it.
- Units differ: OFSS reports in ₹ million, while HCLTech and most others use ₹ crore. Store the unit with every table row in Step 4.
- LTIMindtree is renamed LTM in later filings (the NSE symbol `LTM`); keep the slug `ltimindtree`.

## Rules

- **Idempotent:** hash each document; skip hashes already loaded. Re-running must add zero duplicates.
- **Metadata on every chunk:** `company`, `fiscal_year`, `section`, `page`, `doc_hash`, `source_url`.
- **Admin-only:** end users never upload documents, which keeps the corpus trusted.
- Never ingest `data/test_corpus/` (poisoned fixtures) into a real environment.
