# Second pass: vague search (find a stored item from a related word)

Read only, nothing built or run. Paths are under `../mk-smart-brain-refs/`. Module is `search` unless noted.
Baseline (measured, notebook 12): PostgreSQL 4/10; multilingual-e5-small 7/10, 949 MiB, no cut-off.

## Main finding
No reviewed project turns "lámpara" into "foco" or "regalo" into "flores" by word matching. Both arms also missed
dermatólogo. The reviewed code closes such gaps with a model, or with words stored on the item (aliases, linked names).
No probe was run against any of these ideas: every effect on the 10 queries is unmeasured.

## Takes (evidence in project code)
| # | Idea | Why | Evidence (code) |
|---|---|---|---|
| T1 | Run both arms together and fuse by rank (RRF, k=60, word arm weighted about 1.25) | More than the design; keeps exact words on top, adds meaning. In research 09 section 3.5, not in the roadmap | `logseq/src/main/frontend/worker/search.cljs:216-218,741-767`; `AFFiNE/packages/backend/server/src/plugins/copilot/retrieval/document.ts:173`; `OpenJarvis/rust/crates/openjarvis-tools/src/storage/hybrid.rs:54` |
| T2 | Score floor on the vector arm, measured per model, stored with the model name | Lets the bot say "no encontré". Floors do not transfer between models | floors: `memos/core/memoembedding/memoembedding.go:39` (0.3), `logseq .../search.cljs:20,990` (0.5), `AppFlowy/frontend/rust-lib/flowy-ai/src/embeddings/store.rs:304` (0.4); per model: `basic-memory/src/basic_memory/embedding_models.py:3-16,60-66` |
| T3 | Keep answering with words when the model is down or an item is not embedded yet | An item is findable the moment it is saved; nothing fails | `AFFiNE .../retrieval/document.ts:101-150,253-262` |
| T4 | Store model id with each vector; rank only matching ones; embed in the background | Model can be swapped without wrong results | `memos/core/memoembedding/index.go:95-115`; `siyuan/kernel/model/embedding.go:355,473-480` |
| T5 | If all words (AND) find nothing, retry with OR and prefix `:*` | Natural phrases ("calor en la casa") stop failing on one absent word; "depa" matches "departamento". Only reorders or adds weak hits, so show them after strict ones | `basic-memory/.../repository/postgres_search_query.py:350-367`, gate `search_query.py:319-366` (3+ words, no numbers); `OpenJarvis/.../storage/sqlite.rs:207` |
| T6 | Index the linked names and facts of the item (person, category, project, money direction) in its search text | "plata que me deben", "la obra del depa" resolve from structure, no AI. Module `items`+`search` | `monica/app/Models/Concerns/SearchesRecords.php:58,146` |
| T7 | User-editable "also called" words on an item or category, ranked high | The user fixes a miss once ("foco": lámpara). Module `items` | `siyuan/kernel/model/search.go:2207-2211`; `logseq .../search.cljs:625-645` |
| T8 | Show open items first and done ones in a short second group | Easier on a phone: the live item is not buried under old ones | `super-productivity/src/app/features/search/search-results.util.ts:25-28,73-91` |
| T9 | Measure `paraphrase-multilingual-MiniLM-L12-v2` (and a quantized e5-small) before fixing e5 | May cut the 949 MiB; basic-memory has a measured floor (0.40) for MiniLM. Its size and recall on our probes: not checked | `basic-memory/.../embedding_models.py:22,60-66` |

## Own proposals (no project evidence; for the coordinator to judge)
- P1: when `capture` already calls AI for a message, ask the same call for 3-5 related Spanish words and index them.
  No extra call; never for private or locally parsed items, so it covers only part of the notes. Best candidate for
  dermatólogo, lámpara, regalo.
- P2: a small shipped Spanish word list per category (salud: dermatólogo, gastro; mascota: arenero, gato). No AI.
- P3: after a miss, when the user picks an item from a list, save the query word as its "also called" (T7).

## Skips (ideas)
| Idea | Reason | Evidence |
|---|---|---|
| Cross-encoder reranker | Second model in memory; basic-memory's default is English | code: `khoj/src/khoj/processor/embeddings.py:118-145`; `basic-memory/.../config_models.py:66` |
| LLM plans or expands the query | Extra AI call, sends the query out | code: `nod/src/server/memory-recall.ts:210-250`; `AFFiNE .../copilot/embedding/rerank.ts:18-45` |
| Meilisearch, ParadeDB, Tantivy | Another service or extension; word arm already covered by PostgreSQL | code: `Kindred/backend/app/search.py:88-110`; `vikunja/pkg/db/helpers.go:122-145` |
| Extra typo tolerance (Levenshtein, fuzzy 1) | `pg_trgm` in the design covers it; no probe is a typo | code: `monica/app/Helpers/SearchWords.php:44-55`; `paperless-ngx/src/documents/search/_query.py:344` |
| Title-over-body tiers | Items are one short line | code: `super-productivity/.../search-match.util.ts:41-81`; `nod/src/server/memory-tree.ts:394-415` |
| Autocomplete words | A chat has no search box; revisit for `screens` | code: `paperless-ngx/src/documents/search/_backend.py:988` |
| Threshold on score divided by the best score | The best weak hit always passes | code: `paperless-ngx/.../_backend.py:976-981`; warning in `basic-memory/.../search_reader.py` `fuse` |

Already covered by the design or spike (no action): accent folding on both sides (`vikunja/pkg/db/helpers.go:36,66`;
`n8n/packages/@n8n/utils/src/search/matches-all-terms.ts`; `paperless-ngx/.../_tokenizer.py:83-94`, which also uses a
Spanish stemmer).

## Projects (21 first-pass)
"code" = files read; "grep" = keyword sweep of the clone, then the hits opened.

| Project | Level | Line |
|---|---|---|
| OpenJarvis | code | FTS5 with OR-joined words, RRF, `min_score` default 0 (`tools/storage/context.py:24,184`); default embedder all-MiniLM-L6-v2 (English). Take T1, T5 |
| OpenUltron | code | Renamed copy; `dense.py` identical after renaming. No separate take |
| nod | code | Weighted word count, prefix for 3+ letters, top 10; LLM-planned recall. Skip |
| n8n | code | UI search is all-terms substring and fuzzy bonus; vector stores are workflow nodes for flows the user builds, not item search. Skip |
| Vikunja | code | unaccent ILIKE; fuzzy only with ParadeDB. Skip (covered) |
| Donetick | grep | Skip: no text search over chores in `internal/` (hits are scheduling loops and webhook policy); built frontend showed no search library |
| Super Productivity | code | Accent-folded all-terms, tiers, done section. Take T8 |
| tududi | code | `LOWER LIKE` with trigram GIN index (`backend/utils/searchIndexes.js`, `modules/search/service.js:105-120`); no accent folding. Skip |
| Monica | code | Full text with `simple` language, own accent folding and typo distance, linked names indexed. Take T6 |
| Kindred | code | Meilisearch over contacts only, SQL fallback. Skip |
| Memos | code | Unicode-lower `LIKE` (no accent fold seen) plus optional external embeddings with a floor. Take T2, T4 |
| Khoj | code | pgvector cosine with max distance 0.18 (`database/models/__init__.py:598`, `adapters/__init__.py:2219`), English `gte-small`, reranker. T2 supports; rest skip |
| Letta | docs | Skip: main has no source (`README.md:38`, V1 server on the `archive` branch, not fetched) |
| AFFiNE | code | Lexical and vector fused by rank, degrades to one. Take T1, T3 |
| AppFlowy | code | Local Tantivy (fuzzy on name, `tantivy_state.rs:339`), sqlite-vec with `nomic-embed-text` via Ollama. T2 only |
| AppFlowy-Cloud | code | pgvector, one best chunk per doc, floor 0.2 (`libs/database/src/index/search_ops.rs:75`); vector needs a remote model. Skip |
| SiYuan | code | FTS5 with own tokenizer, alias boost, optional external embeddings and rerank. Take T4, T7 |
| Logseq | code | FTS5 trigram, fuzzy, local 384-d vectors (default all-MiniLM-L6-v2, English), weighted RRF. Take T1, T2, T7 |
| Personal Management System | code | Titles, file names and tags only (`src/Action/Modules/System/SearchAction.php:50-51`). Skip |
| Dotstell | code | `ilike` on titles, 5 per type; vector functions with 0.3 floor (`supabase/schema.sql:200,221`). Skip |
| offPIM | code | lunr in the browser (`src/views/Search.vue:133-165`), no Spanish pipeline seen. Skip |

## New candidates (shallow-cloned 2026-12-22; heads dated the same day)
| Project | Level | Line |
|---|---|---|
| basicmachines-co/basic-memory (AGPL-3.0; Python, PostgreSQL or SQLite, fastembed) | code | Closest to our stack. Take T2, T5, T9. Its fusion is `max + 0.3*min` (`search_reader.py:88,357-403`), an alternative to T1's RRF. Ideas only, no code reuse (licence) |
| paperless-ngx/paperless-ngx (GPL-3.0; Tantivy) | code | Spanish stemmer plus accent folding, opt-in fuzzy, autocomplete. No take beyond what the design has |

## Suggested next measurement
Extend `spikes/search/` with: RRF fusion (T1), a floor picked on queries that should return nothing (none exist in the
method yet; add some), MiniLM-L12 and quantized e5 (T9), and T6/P2 text enrichment. Fix the rules before running, and
score on held-out queries too, since any word list written now knows the probes.
