// Serves the built site the way Cloudflare does (from the root, 404.html for anything missing)
// and opens pages in a real browser, collecting anything that goes wrong. Run `npm run build` first.
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const dist = fileURLToPath(new URL('../dist/', import.meta.url));
const TYPES = { '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2', '.xml': 'application/xml', '.txt': 'text/plain' };

export const docs = JSON.parse(await readFile(new URL('../src/data/docs.json', import.meta.url), 'utf8'));
export const axe = await readFile(new URL('../node_modules/axe-core/axe.min.js', import.meta.url), 'utf8');

export async function startSite() {
  const server = createServer(async (req, res) => {
    const { pathname } = new URL(req.url, 'http://x');
    const inside = normalize(decodeURIComponent(pathname).slice(1) || '.');
    try {
      if (inside.startsWith('..')) throw new Error('outside the site');
      const file = join(dist, inside === '.' || inside.endsWith('/') ? join(inside, 'index.html') : inside);
      const body = await readFile(file);
      res.writeHead(200, { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream' }).end(body);
    } catch {
      res.writeHead(404, { 'content-type': 'text/html' }).end(await readFile(join(dist, '404.html')));
    }
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const origin = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch();
  async function open(path = '/', options = {}) {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce', ...options });
    const page = await context.newPage();
    const problems = [];
    page.on('pageerror', (e) => problems.push(e.message));
    page.on('request', (r) => new URL(r.url()).origin !== origin && problems.push(`request to ${r.url()}`));
    page.on('response', (r) => r.status() >= 400 && r.request().resourceType() !== 'document' && problems.push(`${r.status()} ${r.url()}`));
    const response = await page.goto(origin + path);
    return { page, problems, status: response.status(), close: () => context.close() };
  }
  return { origin, open, stop: async () => { await browser.close(); server.close(); } };
}
