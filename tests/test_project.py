import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from app.processing import extract, extract_rules, normalize, read_document, validate
from tests.fixtures import EXPECTED, make


class Fixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.truth = make(cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_document_formats(self):
        for name in ('invoice.pdf', 'scanned.pdf', 'scan.png', 'scan.jpg', 'fax.tiff',
                     'ledger.csv', 'ledger.xlsx', 'legacy.xls', 'thousand-pages.pdf'):
            with self.subTest(name=name):
                path = self.root / name
                units = []
                text = read_document(str(path), path.suffix, lambda done, total: units.append((done, total)))
                self.assertEqual(units[-1][0], units[-1][1])
                if name == 'thousand-pages.pdf':
                    self.assertEqual(len(units), 1000)
                    self.assertIn('[Page 1000]', text)
                if name == 'ledger.xlsx':
                    self.assertEqual(len(units), 2)
                result, conflicts = extract_rules(text, path.suffix in {'.csv', '.xls', '.xlsx'})
                self.assertEqual(result['invoice_number'], EXPECTED['invoice_number'])
                self.assertEqual(result['total'], EXPECTED['total'])
                self.assertFalse(conflicts)
                if name in {'ledger.csv', 'ledger.xlsx', 'legacy.xls', 'invoice.pdf', 'thousand-pages.pdf'}:
                    self.assertEqual(result, EXPECTED)

    def test_corrupted_file(self):
        with self.assertRaises(Exception):
            read_document(str(self.root / 'corrupted.pdf'), '.pdf', lambda *_: None)

    def test_model_rejects_values_without_matching_evidence(self):
        text = 'Northstar Hardware supplied the device. USD.'
        model = lambda _: {'supplier_name': 'Northstar Hardware', 'customer_name': 'Made Up',
                           'total': 12, 'currency': 'USD',
                           'evidence': {'supplier_name': 'Northstar Hardware', 'total': 'USD', 'currency': 'USD'}}
        result, engine, warnings = extract(text, '.pdf', model)
        self.assertEqual(engine, 'ai+rules')
        self.assertEqual(result['supplier_name'], 'Northstar Hardware')
        self.assertEqual(result['currency'], 'USD')
        self.assertIsNone(result['customer_name'])
        self.assertIsNone(result['total'])
        self.assertFalse(warnings)

    def test_model_failure_preserves_rules(self):
        def broken(_):
            raise TimeoutError()
        result, engine, warnings = extract('Total: 27.12', '.pdf', broken)
        self.assertEqual((result['total'], engine), (27.12, 'rules'))
        self.assertTrue(warnings)

    def test_validation_and_conflicting_values(self):
        self.assertEqual(validate(EXPECTED), [])
        bad = normalize({**EXPECTED, 'invoice_date': '18/11/26', 'tax': 'unknown', 'subtotal': 110,
                         'line_items': [{'description':'Test', 'quantity':2, 'unit_price':6, 'amount':5}]})
        findings = validate(bad)
        self.assertIn('Missing or unreadable tax', findings)
        self.assertIn('Invoice date must use YYYY-MM-DD', findings)
        self.assertTrue(any('quantity times' in finding for finding in findings))
        self.assertIn('Sum of line amounts does not equal subtotal', findings)
        self.assertIn('Subtotal plus tax does not equal total', validate({**EXPECTED, 'total': 1}))
        self.assertEqual(extract_rules('Total: 2\nTotal: 9', False)[1], ['total'])


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        cls.root = root
        cls.truth = make(root)
        import socket
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        cls.base = f'http://127.0.0.1:{port}'
        env = {**os.environ, 'DOCLEDGER_DATA': str(root / 'state')}
        env.pop('OPENAI_API_KEY', None)
        cls.server = subprocess.Popen([sys.executable, '-m', 'app.server', '--demo', '--port', str(port)],
                                      env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.addClassCleanup(cls.temp.cleanup)
        cls.addClassCleanup(cls.stop)
        for _ in range(100):
            try:
                urllib.request.urlopen(cls.base + '/health', timeout=1).close()
                return
            except OSError:
                time.sleep(.05)
        raise RuntimeError('API did not start')

    @classmethod
    def stop(cls):
        cls.server.terminate()
        cls.server.wait(timeout=10)

    def call(self, route, method='GET', data=None, token='docledger-demo'):
        headers = {'Authorization': 'Bearer ' + token}
        if isinstance(data, dict):
            data = json.dumps(data).encode()
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(self.base + route, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=35) as response:
                content = response.read()
                return response.status, json.loads(content) if response.headers.get_content_type() == 'application/json' else content
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def upload(self, filename):
        response, job = self.call('/api/documents?name=' + urllib.parse.quote(filename), 'POST',
                                  (self.root / filename).read_bytes())
        self.assertEqual(response, 202)
        path = '/api/documents/' + job['id']
        for _ in range(500):
            state = self.call(path + '/status')[1]['status']
            if state in {'completed', 'failed'}:
                return path, self.call(path)[1]
            time.sleep(.04)
        self.fail('Job did not reach a terminal state')

    def test_second_instance_cannot_open_the_same_workspace(self):
        env = {**os.environ, 'DOCLEDGER_DATA': str(self.root / 'state')}
        duplicate = subprocess.run([sys.executable, '-m', 'app.server', '--demo'],
                                   env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertIn('Could not lock', duplicate.stderr)
        self.assertEqual(self.call('/api/documents')[0], 200)

    def test_end_to_end(self):
        self.assertEqual(self.call('/api/documents', token='invalid')[0], 401)
        self.assertEqual(self.call('/api/documents?name=fake.exe', 'POST', b'file')[0], 415)
        path, pdf = self.upload('invoice.pdf')
        self.assertEqual(pdf['result'], EXPECTED)
        self.assertEqual(pdf['units_done'], 2)
        self.assertIn(b'[Page 2]', self.call(path + '/text')[1])
        sheet_path, sheet = self.upload('ledger.xlsx')
        self.assertTrue(sheet['needs_review'])
        self.assertEqual(sheet['duplicates'][0]['id'], pdf['id'])
        self.assertTrue(self.call(path)[1]['needs_review'])
        for mode, query in [('keyword', 'DL-1042'), ('semantic', 'laptop')]:
            url = f'/api/documents?mode={mode}&status=completed&q={query}'
            self.assertEqual(len(self.call(url)[1]['documents']), 2)
        comparison = '/api/compare?left=' + pdf['id'] + '&right=' + sheet['id']
        self.assertTrue(all(row['status'] == 'match' for row in self.call(comparison)[1]['fields']))
        _, copy = self.upload('copy.pdf')
        pdf_pair = '/api/compare?left=' + pdf['id'] + '&right=' + copy['id']
        self.assertEqual(self.call(pdf_pair)[1]['fields'][0]['status'], 'mismatch')
        code, edited = self.call(sheet_path, 'PATCH', {'revision': 0, 'result': {'total': '150'}})
        self.assertEqual(code, 200)
        self.assertIn('Subtotal plus tax does not equal total', edited['issues'])
        self.assertEqual(self.call(sheet_path, 'PATCH', {'revision': 0, 'result': {'total': '100'}})[0], 409)
        self.assertEqual(edited['history'][0]['action'], 'corrected')
        failed_path, failed = self.upload('corrupted.pdf')
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(self.call(failed_path + '/retry', 'POST')[0], 202)
        self.assertEqual(self.call(path + '/retry', 'POST')[0], 409)
        for _ in range(100):
            retried = self.call(failed_path)[1]
            if retried['status'] == 'failed':
                break
            time.sleep(.05)
        self.assertEqual(retried['status'], 'failed')
        self.assertEqual([event['action'] for event in retried['history']].count('failed'), 2)


if __name__ == '__main__':
    unittest.main()
