# Architecture and schema

![DocLedger deployment and document processing architecture](diagrams/architecture.svg)

A stream upload writes the file under a generated identifier and commits the queued job only after the write succeeds. The client polls separately. The background worker claims jobs with an immediate transaction and records progress as each page, sheet, or frame finishes. The process holds an exclusive lock for the data directory. Restarting it requeues interrupted jobs. A failed job can be requeued using its original source file. Manual corrections use a revision number to prevent overwriting concurrent edits.

The worker uses PyMuPDF for text and rasterization, Pillow for image cleanup, Tesseract for OCR, openpyxl and xlrd for workbooks, and Python's CSV reader. Rule extraction handles labeled headers and supported table layouts. The optional model complements the rules by suggesting evidence-backed fields. Validation uses decimal comparisons with a tolerance of 0.02, records missing and invalid values, and checks duplicate file fingerprints or supplier/invoice identities. Comparisons report field status independently. Monetary checks across documents require matching explicit currency.

![DocLedger SQLite schema and table relationships](diagrams/database-schema.svg)

| Table | Key | Contents |
|---|---|---|
| `documents` | `id` | Metadata, original SHA-256, normalized invoice identity, status, progress, source text, structured result, findings, runtime, revision and concept vector |
| `events` | `id`, with `document_id` referencing `documents.id` | Queue, processing, completion, retry, failure and correction history |
| `documents_fts` | Indexed FTS5 entry with unindexed `document_id` | Filename, extracted source text and projected structured result |

One document has many events. The original binary is stored under the document ID in the upload volume. The text index is updated transactionally with the normalized record. Concept search scans compact vectors and ranks nonzero similarities. The executable definitions and indexes live in [schema.sql](../app/schema.sql).
