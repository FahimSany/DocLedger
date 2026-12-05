"""Generate reproducible offline extraction metrics through the processing pipeline."""
import argparse
import json
import os
import platform
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from app.processing import extract, read_document
from tests.fixtures import make

COLUMNS = ('invoice_number', 'invoice_date', 'supplier_name', 'customer_name',
           'subtotal', 'tax', 'total', 'currency', 'line_items')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=Path('docs/evaluation.md'))
    args = parser.parse_args()
    os.environ.pop('OPENAI_API_KEY', None)
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for name, truth in make(root).items():
            file = root / name
            start = time.perf_counter()
            try:
                text = read_document(str(file), file.suffix, lambda *_: None)
                predicted, _, _ = extract(text, file.suffix)
                status = 'Completed'
            except Exception:
                predicted = {}
                status = 'Failed'
            elapsed = (time.perf_counter() - start) * 1000
            hits = {field: field in predicted and predicted[field] == truth[field]
                    for field in COLUMNS} if truth else {}
            rows.append((name, status, elapsed, hits))
    labeled = [row for row in rows if row[3]]
    success = sum(row[1] == 'Completed' for row in rows)
    hits = sum(sum(row[3].values()) for row in labeled)
    eligible = len(labeled) * len(COLUMNS)
    average = statistics.mean(row[2] for row in labeled)
    median = statistics.median(row[2] for row in labeled)
    version = subprocess.check_output(['tesseract', '--version'], text=True).splitlines()[0]
    pct = lambda good, total: f'{good / total:.1%}'
    lines = [
        '# DocLedger evaluation', '',
        'The benchmark runs the real parsers and Tesseract OCR on synthetic labeled invoices. '
        'Test documents share a common layout and vocabulary. The results measure this dataset and machine.',
        '',
        f'Python {platform.python_version()} · {version} · sequential, one run per fixture · rules mode.',
        '',
        '| Metric | Measured result |', '|---|---:|',
        f'| Field exact-match accuracy | {hits}/{eligible} ({pct(hits, eligible)}) |',
        f'| Document processing success | {success}/{len(rows)} ({pct(success, len(rows))}) |',
        f'| Document processing failure | {len(rows)-success}/{len(rows)} ({pct(len(rows)-success, len(rows))}) |',
        f'| Mean labeled document processing time | {average:.1f} ms |',
        f'| Median labeled document processing time | {median:.1f} ms |',
        '', 'The failure fixture is deliberately corrupted. Elapsed time covers file parsing, OCR, and extraction. '
        'It excludes upload, queue wait, writes, and UI polling. One line-item field scores as correct only when '
        'the complete normalized array matches. A correctly returned null counts as a match on the labeled missing-tax fixture.',
        '', '| Document | Outcome | Time (ms) | Exact fields |', '|---|---|---:|---:|',
    ]
    for name, status, elapsed, marks in rows:
        count = f'{sum(marks.values())}/{len(marks)}' if marks else '—'
        lines.append(f'| {name} | {status} | {elapsed:.1f} | {count} |')
    lines += ['', '| Field | Exact matches |', '|---|---:|']
    lines += [f'| {field.replace("_", " ")} | {sum(row[3][field] for row in labeled)}/{len(labeled)} |' for field in COLUMNS]
    lines += ['', 'The 1,000-page case uses digital text. Scanned fixtures are one page plus a two-frame TIFF. '
              'Live model accuracy, high-volume load, and 1,000-page scanned latency remain unmeasured. '
              'Model response handling is covered by deterministic test doubles.', '',
              'Reproduce from the repository root with `python -m scripts.evaluate`.']
    args.output.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines[:17]))


if __name__ == '__main__':
    main()
