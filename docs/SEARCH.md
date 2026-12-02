# LifeVault v0.1.0 — Full-Text Search Design (SQLite FTS5 + jieba)

## 1. Core Strategy
SQLite FTS5's default `unicode61` tokenizer splits on whitespace/punctuation, which fails on unsegmented Chinese sentences (verified in `PRE-DEVELOPMENT-REPORT.md`). Meanwhile, FTS5 `trigram` requires at least 3 characters and cannot match 2-character Chinese terms like `电机`, `极限`, `列表`.

Therefore, LifeVault v0.1.0 uses:
1. **Indexing Time**:
   - Load `jieba` as a **lazy process-wide singleton** (~60MB RAM once, never duplicated per request).
   - Segment `filename`, `relative_path`, and `raw_text` using `jieba.cut_for_search()` (search mode produces both compound words and constituent 2-char words, e.g. `电机驱动芯片` → `电机 驱动 芯片 电机驱动 电机驱动芯片`).
   - Normalize whitespace, preserve English/numeric tokens, and store space-joined tokens in `assets_fts` (`tokenize='unicode61 remove_diacritics 2'`).
2. **Query Time**:
   - Trim query; strip/escape FTS5 syntax metacharacters (`"`, `*`, `^`, `(`, `)`, `:`, `-`, `+`, `OR`, `AND`, `NOT`) so user input never triggers SQLite FTS5 syntax errors.
   - Tokenize query with `jieba.cut()` (filter whitespace-only tokens).
   - Build safe FTS5 `MATCH` query combining tokens (AND semantics across terms; quoted phrases for safety).
   - **Single-Character / Zero-Hit Fallback**: If the query is a single CJK character (e.g. `电`) or FTS5 returns 0 hits for a short query (≤ 2 chars), fall back cleanly to parameterized `LIKE` against `assets.filename`, `assets.relative_path`, and `asset_contents.raw_text`, setting `fallback_used: true` in the API response.
3. **Ranking, Snippets & Highlights**:
   - Rank FTS5 results using `bm25(assets_fts, 0.0, 5.0, 2.0, 1.0)` (higher weight for filename > path > body).
   - Generate concise context snippets (~160 chars around the earliest matched token) from `raw_text`, HTML-escape all source characters, and wrap matched terms in `<mark>...</mark>`.
   - For PDFs with `pages_json`, detect the first page containing a matched term and return `matched_page`.

## 2. Mandatory Verification Keywords
Every release gate must verify non-empty, accurate matches against `~/LifeVault-Test` and dedicated test fixtures for:
- `极限`
- `电机`
- `Python`
- `Linux`
- `DeepSeek`
- `Python 列表`
- `电机驱动芯片`
- Single Chinese character fallback (e.g., `电`)
- Mixed Chinese/English, special characters (`C++`, `a+b`, `"quoted"`), and zero-result queries.
