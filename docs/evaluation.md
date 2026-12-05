# DocLedger evaluation

The benchmark runs the real parsers and Tesseract OCR on synthetic labeled invoices. Test documents share a common layout and vocabulary. The results measure this dataset and machine.

Python 3.12.16 · tesseract 5.5.0 · sequential, one run per fixture · rules mode.

| Metric | Measured result |
|---|---:|
| Field exact-match accuracy | 108/108 (100.0%) |
| Document processing success | 12/13 (92.3%) |
| Document processing failure | 1/13 (7.7%) |
| Mean labeled document processing time | 181.1 ms |
| Median labeled document processing time | 7.2 ms |

The failure fixture is deliberately corrupted. Elapsed time covers file parsing, OCR, and extraction. It excludes upload, queue wait, writes, and UI polling. One line-item field scores as correct only when the complete normalized array matches. A correctly returned null counts as a match on the labeled missing-tax fixture.

| Document | Outcome | Time (ms) | Exact fields |
|---|---|---:|---:|
| invoice.pdf | Completed | 8.7 | 9/9 |
| thousand-pages.pdf | Completed | 490.4 | 9/9 |
| scan.png | Completed | 376.1 | 9/9 |
| scan.jpg | Completed | 302.2 | 9/9 |
| fax.tiff | Completed | 521.2 | 9/9 |
| scanned.pdf | Completed | 460.0 | 9/9 |
| ledger.csv | Completed | 1.8 | 9/9 |
| ledger.xlsx | Completed | 5.7 | 9/9 |
| legacy.xls | Completed | 0.7 | 9/9 |
| copy.pdf | Completed | 2.7 | 9/9 |
| corrupted.pdf | Failed | 0.2 | — |
| missing-tax.pdf | Completed | 2.2 | 9/9 |
| mismatch.pdf | Completed | 2.1 | 9/9 |

| Field | Exact matches |
|---|---:|
| invoice number | 12/12 |
| invoice date | 12/12 |
| supplier name | 12/12 |
| customer name | 12/12 |
| subtotal | 12/12 |
| tax | 12/12 |
| total | 12/12 |
| currency | 12/12 |
| line items | 12/12 |

The 1,000-page case uses digital text. Scanned fixtures are one page plus a two-frame TIFF. Live model accuracy, high-volume load, and 1,000-page scanned latency remain unmeasured. Model response handling is covered by deterministic test doubles.

Reproduce from the repository root with `python -m scripts.evaluate`.
