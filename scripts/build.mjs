import { mkdir, copyFile, writeFile } from 'node:fs/promises';
import { build } from 'esbuild';

const endpoint = process.env.DOCLEDGER_API_URL || '';
if (endpoint && (new URL(endpoint).protocol !== 'https:' || new URL(endpoint).origin !== endpoint)) {
  throw new Error('DOCLEDGER_API_URL must be a bare HTTPS origin without a trailing slash.');
}
if (process.env.VERCEL && !endpoint) throw new Error('Set DOCLEDGER_API_URL in Vercel before building.');
await mkdir('dist', { recursive: true });
await copyFile('web/style.css', 'dist/style.css');
await copyFile('web/index.html', 'dist/index.html');
await writeFile('dist/config.js', 'window.DOCLEDGER_API = ' + JSON.stringify(endpoint) + ';\n');
await build({ entryPoints: ['web/react-entry.mjs'], bundle: true, minify: true, outfile: 'dist/bundle.js' });
