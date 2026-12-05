"""Reproducible labeled fixtures. No external documents or personal information."""
import csv
import struct
from pathlib import Path

import fitz
import openpyxl
from PIL import Image, ImageDraw, ImageFont

EXPECTED = {
    'invoice_number': 'DL-1042', 'invoice_date': '2026-11-18', 'supplier_name': 'Northstar Hardware',
    'customer_name': 'Harbor Studio', 'subtotal': 120.0, 'tax': 12.0, 'total': 132.0,
    'currency': 'USD', 'line_items': [{'description': 'Notebook', 'quantity': 2.0, 'unit_price': 60.0, 'amount': 120.0}],
}
LABELS = ['Invoice Number', 'Invoice Date', 'Supplier', 'Customer', 'Subtotal', 'Tax', 'Total', 'Currency']
TEXT = [f'{label}: {EXPECTED[field]}' for label, field in zip(LABELS, tuple(EXPECTED)[:-1])]
LINE = 'Notebook | 2 | 60 | 120'
ROWS = list(zip(LABELS, list(EXPECTED.values())[:-1])) + [
    ('Description', 'Quantity', 'Unit Price', 'Amount'), ('Notebook', 2, 60, 120),
]


def pdf(path, lines, pages=2):
    with fitz.open() as book:
        for index in range(pages):
            page = book.new_page()
            text = '\n'.join(lines) if index == 0 else f'Continued reference page {index + 1} for document processing evaluation.'
            page.insert_text((55, 60), text, fontsize=13)
        book.save(path)


def make(root: Path):
    root.mkdir(exist_ok=True, parents=True)
    pdf(root / 'invoice.pdf', TEXT + [LINE])
    pdf(root / 'copy.pdf', [item.replace('DL-1042', 'DL-1043') for item in TEXT] + [LINE], 1)
    pdf(root / 'thousand-pages.pdf', TEXT + [LINE], 1000)
    font_path = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
    font = ImageFont.truetype(font_path, 34)
    scan = Image.new('RGB', (1230, 650), '#d0d0d0')
    draw = ImageDraw.Draw(scan)
    for index, text in enumerate(TEXT + [LINE]):
        draw.text((65, 60 + index * 55), text, font=font, fill='#606060')
    scan.save(root / 'scan.png')
    scan.save(root / 'scan.jpg', quality=55)
    scan.save(root / 'fax.tiff', save_all=True, append_images=[Image.new('RGB', (1230, 650), 'white')])
    with fitz.open() as book:
        page = book.new_page(width=615, height=325)
        page.insert_image(page.rect, filename=str(root / 'scan.png'))
        book.save(root / 'scanned.pdf')
    with (root / 'ledger.csv').open('w', newline='', encoding='utf-8') as target:
        csv.writer(target).writerows(ROWS)
    book = openpyxl.Workbook()
    book.active.title = 'Summary'
    for row in ROWS[:-2]:
        book.active.append(row)
    page = book.create_sheet('Lines')
    for row in ROWS[-2:]:
        page.append(row)
    book.save(root / 'ledger.xlsx')
    book.close()
    # BIFF2 is a genuine legacy Excel binary format supported by xlrd.
    def record(code, content):
        return struct.pack('<HH', code, len(content)) + content
    binary = record(9, struct.pack('<HH', 2, 0x10))
    for row_index, row in enumerate(ROWS):
        for col_index, element in enumerate(row):
            value = str(element).encode('ascii')
            binary += record(4, struct.pack('<HH3xB', row_index, col_index, len(value)) + value)
    (root / 'legacy.xls').write_bytes(binary + record(10, b''))
    (root / 'corrupted.pdf').write_bytes(b'This is a damaged PDF fixture.\n')
    missing = [line for line in TEXT if not line.startswith('Tax:')]
    pdf(root / 'missing-tax.pdf', missing + [LINE], 1)
    disagreement = [line.replace('Total: 132.0', 'Total: 142.0') for line in TEXT]
    pdf(root / 'mismatch.pdf', disagreement + [LINE], 1)
    return {
        **dict.fromkeys(('invoice.pdf','thousand-pages.pdf','scan.png','scan.jpg','fax.tiff','scanned.pdf',
                         'ledger.csv','ledger.xlsx','legacy.xls'), EXPECTED),
        'copy.pdf': {**EXPECTED, 'invoice_number': 'DL-1043'},
        'corrupted.pdf': None, 'missing-tax.pdf': {**EXPECTED, 'tax': None},
        'mismatch.pdf': {**EXPECTED, 'total': 142.0},
    }
