# DocLedger

DocLedger turns invoices, receipts and supporting files into reviewable invoice records. It includes a Vercel web deployment and a persistent API and OCR service in one repository.

## Architecture diagrams

### Deployment and processing

![DocLedger deployment and document processing architecture](docs/diagrams/architecture.svg)

### Database schema

![DocLedger SQLite schema and table relationships](docs/diagrams/database-schema.svg)

## Run on Windows (Command Prompt)

Install Python 3.12 and Node.js 22 or later. In the directory containing `package.json`:

```bat
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
npm ci
npm run build
python -m app.server --demo
```

Open <http://127.0.0.1:8000> and enter `docledger-demo`. For scanned PDFs and images, install Tesseract 5 with English OCR data and check `tesseract --version`. If the executable is installed outside your PATH, set its actual location before starting the server. For example:

```bat
set "TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe"
```

## Run on Linux, macOS or WSL

Use Linux, macOS, or WSL with Python 3.12, Node.js 22 or later, and Tesseract 5 with English data. The generated test images also need the DejaVu Sans TrueType font at `/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf`. On Ubuntu or WSL, install it with `sudo apt install tesseract-ocr tesseract-ocr-eng fonts-dejavu-core`.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
npm ci
npm run build
python -m app.server --demo
```

Open <http://127.0.0.1:8000> and enter `docledger-demo`. This mode binds to loopback. Choose files from [examples](examples), then click a document to inspect its results. Upload `invoice.pdf` and `ledger.xlsx` together to exercise duplicate detection and cross-verification. In `mismatch.pdf`, correct the total to `132`. Upload `corrupted.pdf` to try failure handling and retry. Upload `scan.png` to exercise OCR.

The [recorded walkthrough](docs/walkthrough.mp4) demonstrates the built application.

## Deploy to Vercel

The web interface uses a static React build. The browser uploads directly to the API origin, which writes the source to a persistent volume and queues it for a background worker. This keeps large uploads and long OCR jobs independent of Vercel Function request size and runtime limits.

1. Push this repository to a Git provider connected to Vercel. Import the repository and keep the project root at the directory containing `vercel.json`. The build command is `npm run build` and the output directory is `dist`. Record the Vercel project domain.
2. Deploy the root Dockerfile on a Docker host with a persistent local disk and HTTPS ingress. Use one replica. Mount the durable disk at `/data`, writable by UID/GID `10001`. Set the ingress body cap to at least 100 MiB. The origin points to the HTTPS endpoint of this service, with no trailing slash.
3. Set the following environment variables. Generate the token with `python -c "import secrets; print(secrets.token_urlsafe(32))"` and share it only with workspace reviewers.
4. Deploy or redeploy Vercel after setting `DOCLEDGER_API_URL`. Open the deployed site, connect with the workspace token, and upload `examples/invoice.pdf`. Check extraction, search, and a page reload.

| Variable | Set on | Value |
|---|---|---|
| `DOCLEDGER_API_URL` | Vercel build | HTTPS API origin, e.g. `https://api.example.com` |
| `DOCLEDGER_TOKEN` | API service | Private random token, at least 32 characters |
| `DOCLEDGER_ORIGINS` | API service | Comma-separated exact origins for the Vercel domains you authorize |
| `OPENAI_API_KEY` | API service, optional | Enables model-assisted extraction |
| `OPENAI_MODEL` | API service, optional | Defaults to `gpt-4o-mini` |
| `AI_MAX_CHUNKS` | API service, optional | Defaults to 12 chunks per document |
| `TESSERACT_CMD` | API service, optional | Full path to the OCR executable if it is outside PATH |
| `OCR_LANG` | API service, optional | Defaults to `eng`. Install corresponding Tesseract language data when changing it |

If preview builds are needed, set the API origin for the Preview environment and allow the exact preview origin in `DOCLEDGER_ORIGINS`. Rebuild after API origin changes. `DOCLEDGER_API_URL` is public configuration. Keep the workspace token and model key out of Vercel build variables.

Run locally with the same Docker image:

```sh
docker build -t docledger .
docker volume create docledger-data
export DOCLEDGER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
docker run --rm -p 127.0.0.1:8000:8000 -v docledger-data:/data -e DOCLEDGER_TOKEN docledger
```

The container also serves a same-origin build for local smoke checks. For Vercel configuration and Function limits, see [Vercel build configuration](https://vercel.com/docs/builds/configure-a-build) and [request size documentation](https://vercel.com/docs/errors/function_payload_too_large).

## API

All `/api` routes accept `Authorization: Bearer <workspace-token>`. The data model assumes one trusted workspace.

| Method and route | Purpose |
|---|---|
| `GET /health` | Public service liveness |
| `POST /api/documents?name=invoice.pdf` | Streams one raw file, returns HTTP 202 and its document ID. Submit one request per file |
| `GET /api/documents?status=completed&q=notebook&mode=keyword&offset=0` | Search or filter documents, 50 per page. Modes are `keyword` and `semantic` |
| `GET /api/documents/{id}/status` | Job state, progress and errors |
| `GET /api/documents/{id}` | Extracted JSON, validation, duplicate candidates and history |
| `GET /api/documents/{id}/text` | Complete extracted source text |
| `PATCH /api/documents/{id}` | Apply a partial correction with the current revision and rerun validation |
| `POST /api/documents/{id}/retry` | Requeue a failed job |
| `GET /api/compare?left={id}&right={id}` | Compare two completed documents field by field |

```sh
curl -H "Authorization: Bearer $DOCLEDGER_TOKEN" \
  -H 'Content-Type: application/octet-stream' --data-binary @examples/invoice.pdf \
  'http://127.0.0.1:8000/api/documents?name=invoice.pdf'
```

Example PATCH body: `{"revision":0,"result":{"total":132}}`. A stale revision returns 409. Set a field to `null` to clear it. To change line items, submit the revised `line_items` array under `result`.

## Data handling and limits

- The persistent volume contains documents, extracted data, the queue, and history. Back up the database with SQLite's backup mechanism and retain the paired upload directory. Use encrypted storage and limit access to the service.
- A workspace token authorizes the entire workspace. It is kept in browser session storage. Use HTTPS, rotate the token when sharing ends, and use a reverse proxy with rate limits and restricted ingress for deployment.
- Upload cap is 100 MiB per document. A PDF can contain up to 1,200 pages. OCR is sequential, English by default, and times out per page. The worker uses digital PDF text when enough readable characters are present, and falls back to page OCR. Mixed text and scans on a single digital page may require review.
- Row-oriented CSVs with invoice numbers group rows by invoice number. The supplied dataset layout (customer names, product or stock code, quantity, amount and invoice date) imports one record per row when the invoice number is blank. Missing fields are flagged, and ambiguous dates are preserved for review. The upload ID opens the first record and its history reports the batch count. Search the original filename to find the batch records. The PDF and workbook extraction model continues to represent one invoice per file. Conflicting header values are cleared and flagged. Workbook formula cells use cached results and are never executed.
- Keyword search uses SQLite FTS5. Semantic search uses cosine similarity over a small built-in business vocabulary. Its coverage is limited to the included concepts.
- SQLite and a single queue worker simplify assignment deployment. The current service needs a single instance on a persistent local volume. Parallel workers and high-volume production use would need a shared queue, scalable storage and a database such as PostgreSQL.
- The model is optional. Enabling it sends bounded chunks of extracted text to OpenAI. Keep it disabled for documents that are prohibited from leaving the deployment environment. Offline extraction can be used to evaluate the app without credentials.

## Verification and docs

```sh
python -m unittest discover -v
python -m scripts.evaluate
DOCLEDGER_API_URL=https://api.example.com VERCEL=1 npm run build
```

- [Architecture and schema](docs/architecture.md) and [SQL DDL](app/schema.sql)
- [Measured evaluation](docs/evaluation.md) and [automated test output](docs/test-results.txt)
- [AI prompt and disclosure](docs/ai-disclosure.md)
