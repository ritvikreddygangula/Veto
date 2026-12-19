// The built site in a real browser, served the way Cloudflare serves it: from the root, with
// 404.html for anything missing. Run `npm run build` first.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, normalize } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const dist = fileURLToPath(new URL('../dist/', import.meta.url));
const veto = JSON.parse(await readFile(new URL('../src/generated/veto.json', import.meta.url), 'utf8'));
const TYPES = { '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2', '.xml': 'application/xml', '.txt': 'text/plain' };
const WORD = { allow: 'Allowed', block: 'Blocked', require_approval: 'Needs a person' };

let server, browser, origin;

before(async () => {
  server = createServer(async (req, res) => {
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
  origin = `http://127.0.0.1:${server.address().port}`;
  browser = await chromium.launch();
});

after(async () => {
  await browser?.close();
  server?.close();
});

async function open(path = '/', options = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce', ...options });
  const page = await context.newPage();
  const problems = [];
  page.on('pageerror', (e) => problems.push(e.message));
  page.on('request', (r) => new URL(r.url()).origin !== origin && problems.push(`request to ${r.url()}`));
  page.on('response', (r) => r.status() >= 400 && r.request().resourceType() !== 'document' && problems.push(`${r.status()} ${r.url()}`));
  await page.goto(origin + path);
  return { page, problems, close: () => context.close() };
}

// Which side of the line a row's call is drawn on: left is blocked, across it is waiting, right is allowed.
function side(row) {
  const call = row.querySelector('.row__call').getBoundingClientRect();
  const line = row.querySelector('.row__line').getBoundingClientRect();
  return call.right <= line.left + 0.5 ? 'block' : call.left >= line.right - 0.5 ? 'allow' : 'require_approval';
}

test('every example row is drawn where its answer says', async () => {
  const { page, close } = await open();
  for (const row of await page.locator('.row').all()) {
    assert.equal(await row.evaluate(side), await row.getAttribute('data-decision'), await row.locator('.sr').textContent());
  }
  await close();
});

test('the demo gives the answers the engine gave', async () => {
  const { page, problems, close } = await open();
  const ids = veto.calls.map((c) => c.id);
  const clicks = ['refund-40', 'lookup', 'refund-40', 'refund-250', 'refund-900', 'email-stranger', 'email-buyer', 'email-customer', 'lookup', 'lookup', 'refund-40', 'refund-40'].filter((c) => ids.includes(c));
  const counts = ids.map(() => 0);
  const seen = new Set();
  for (const id of clicks) {
    const c = ids.indexOf(id);
    const want = veto.demo.answers[veto.demo.states[counts.join('')][c]];
    counts[c] = Math.min(counts[c] + 1, 2);
    await page.click(`[data-call="${id}"]`);
    const row = page.locator('[data-run] .row').last();
    assert.equal(await row.getAttribute('data-decision'), want.decision, id);
    assert.equal(await page.textContent('.answer__word'), WORD[want.decision]);
    assert.equal(await row.locator('.row__out b').textContent(), WORD[want.decision]);
    for (const p of want.policies) {
      const { message } = veto.policies.find((q) => q.id === p);
      assert.ok((await page.textContent('.answer__why')).includes(message), message);
    }
    // Where the call ends up has to say the same thing.
    assert.equal(await row.evaluate(side), want.decision, `${id} is drawn on the wrong side of the line`);
    seen.add(want.decision);
  }
  assert.equal(seen.size, 3);
  await page.click('[data-again]');
  assert.equal(await page.locator('[data-run] .row').count(), 0);
  await page.click('[data-call="refund-40"]');
  assert.equal(await page.textContent('.answer__word'), 'Blocked');
  assert.deepEqual(problems, []);
  await close();
});

test('the demo works from the keyboard', async () => {
  const { page, close } = await open();
  await page.focus('[data-call="lookup"]');
  await page.keyboard.press('Enter');
  assert.equal(await page.textContent('.answer__word'), 'Allowed');
  assert.equal(await page.evaluate(() => document.activeElement.dataset.call), 'lookup');
  await close();
});

test('each rule shows its own source', async () => {
  const { page, close } = await open();
  for (const { id } of veto.policies) {
    await page.click(`[data-rule="${id}"]`);
    const shown = await page.locator('[data-source]:visible').allTextContents();
    assert.equal(shown.length, 1);
    assert.ok(shown[0].includes(`id: ${id}`) && shown[0].includes('violation:'));
  }
  await close();
});

test('everything is there without JavaScript', async () => {
  const { page, close } = await open('/', { javaScriptEnabled: false });
  assert.equal(await page.locator('[data-run] .row').count(), 3);
  assert.equal(await page.locator('.panel--run .row__out b').first().isVisible(), true);
  assert.equal(await page.locator('.panel--run .row__call').first().isVisible(), true);
  for (const heading of ['Now you be the agent', 'What it can do', 'Rules you can read', 'We tried to get past it']) {
    assert.equal(await page.getByRole('heading', { name: heading }).isVisible(), true, heading);
  }
  await close();
});

test('nothing runs off the page at any width, and every word stays readable', async () => {
  for (const width of [360, 390, 600, 800, 801, 1024, 1280, 1920]) {
    const { page, close } = await open('/', { viewport: { width, height: 800 } });
    for (const { id } of veto.calls) await page.click(`[data-call="${id}"]`);
    const { overflow, wide, cut } = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth - innerWidth,
      wide: [...document.querySelectorAll('body *')].filter((e) => e.getBoundingClientRect().right > innerWidth + 0.5).map((e) => `${e.tagName}.${e.className} ${Math.round(e.getBoundingClientRect().right)}`).slice(0, 8),
      cut: [...document.querySelectorAll('.row__out')].filter((b) => {
        const r = b.getBoundingClientRect();
        return r.left < 0 || r.right > innerWidth;
      }).map((b) => b.textContent),
    }));
    assert.ok(overflow <= 0, `${width}px scrolls sideways by ${overflow}: ${wide.join(', ')}`);
    assert.deepEqual(cut, [], `cut off at ${width}px`);
    // A call is drawn inside a strip that clips; none may be cut by its edges.
    const clipped = await page.evaluate(() => [...document.querySelectorAll('.row__call')].filter((call) => {
      const r = call.getBoundingClientRect();
      const t = call.closest('.row__track').getBoundingClientRect();
      return r.left < t.left - 0.5 || r.right > t.right + 0.5 || call.scrollWidth > call.clientWidth;
    }).map((call) => call.textContent));
    assert.deepEqual(clipped, [], `calls cut off at ${width}px`);
    await page.goto(`${origin}/start/`);
    assert.ok((await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)) <= 0, `setup page at ${width}px`);
    await close();
  }
});

test('going from page to page is wiped in by the line, both ways', async () => {
  const { page, problems, close } = await open('/', { reducedMotion: 'no-preference' });
  await page.addInitScript(() => addEventListener('pagereveal', (e) => { window.wiped = Boolean(e.viewTransition); }));
  for (const [selector, path] of [['.hero .button', '/start/'], ['.top__name', '/'], ['.top__cta', '/start/']]) {
    await page.click(selector);
    await page.waitForURL(origin + path);
    await page.waitForTimeout(900);
    assert.equal(await page.evaluate(() => window.wiped), true, `to ${path}`);
  }
  assert.deepEqual(problems, []);
  await close();
});

test('on a phone, the menu reaches every section and closes after a pick', async () => {
  const { page, close } = await open('/', { viewport: { width: 390, height: 844 } });
  assert.equal(await page.locator('.top__nav').isVisible(), false);
  await page.click('[data-menu] summary');
  const links = page.locator('[data-menu] nav a');
  assert.deepEqual(await links.allTextContents(), ['How it works', 'Try it', 'Rules', 'Proof', 'Docs', 'Contact', 'GitHub']);
  await links.filter({ hasText: 'Rules' }).click();
  await page.waitForURL(/#rules$/);
  assert.equal(await page.locator('[data-menu]').getAttribute('open'), null);
  await page.click('[data-menu] summary');
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('[data-menu] nav').isVisible(), false);
  await close();
});

const background = (page) => page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor);

test('the page follows the system theme, and a choice of light or dark is kept', async () => {
  const { page, close } = await open('/', { colorScheme: 'dark' });
  assert.equal(await background(page), 'rgb(10, 14, 28)');
  assert.equal(await page.getAttribute('[data-theme-toggle]', 'aria-pressed'), 'true');
  await page.click('[data-theme-toggle]');
  await page.waitForTimeout(50); // the reduced-motion transition is one frame
  assert.equal(await background(page), 'rgb(255, 255, 255)');
  assert.equal(await page.getAttribute('[data-theme-toggle]', 'aria-pressed'), 'false');
  await page.goto(`${origin}/start/`);
  assert.equal(await background(page), 'rgb(255, 255, 255)', 'the choice carries to the next page');
  await close();
});

test('text is readable in both themes', async () => {
  const axe = await readFile(new URL('../node_modules/axe-core/axe.min.js', import.meta.url), 'utf8');
  for (const colorScheme of ['light', 'dark']) {
    for (const path of ['/', '/start/', '/no/such/page/']) {
      const { page, close } = await open(path, { colorScheme });
      await page.addScriptTag({ content: axe });
      const bad = await page.evaluate(async () => {
        const r = await window.axe.run(document, { runOnly: ['color-contrast'] });
        return r.violations.flatMap((v) => v.nodes.map((n) => `${n.target.join(' ')}: ${n.any[0]?.message}`));
      });
      assert.deepEqual(bad, [], `${colorScheme} ${path}`);
      await close();
    }
  }
});

test('links that leave the site open in a new tab, and say so', async () => {
  for (const path of ['/', '/start/', '/no/such/page/']) {
    const { page, close } = await open(path);
    const out = await page.$$eval('a[href^="http"]', (as) => as.filter((a) => new URL(a.href).origin !== location.origin).map((a) => ({
      href: a.href, target: a.target, rel: a.rel, said: document.getElementById(a.getAttribute('aria-describedby'))?.textContent,
    })));
    assert.ok(out.length > 0, path);
    for (const a of out) {
      assert.equal(a.target, '_blank', `${path} ${a.href}`);
      assert.match(a.rel, /noopener/, a.href);
      assert.equal(a.said, 'Opens in a new tab', a.href);
    }
    await close();
  }
});

test('the setup page marks the step being read', async () => {
  const { page, close } = await open('/start/');
  for (const id of ['guard', 'rule', 'test']) {
    await page.evaluate((x) => document.getElementById(x).scrollIntoView(), id);
    await page.waitForSelector(`[data-step][href="#${id}"][aria-current="step"]`, { timeout: 2000 });
    assert.equal(await page.locator('[data-step][aria-current]').count(), 1);
  }
  await close();
});

test('the first screen shows every example call on common laptop sizes', async () => {
  for (const [width, height] of [[1280, 640], [1366, 768], [1440, 900], [1920, 1080]]) {
    const { page, close } = await open('/', { viewport: { width, height } });
    const bottom = await page.locator('.panel--run .row').last().evaluate((el) => el.getBoundingClientRect().bottom);
    assert.ok(bottom <= height, `last call ends at ${Math.round(bottom)} on ${width}x${height}`);
    await close();
  }
});

test('every link inside the site leads somewhere, and a missing page says so', async () => {
  const { page, close } = await open();
  for (const from of ['/', '/start/', '/no/such/page/']) {
    const response = await page.goto(origin + from);
    assert.equal(response.status(), from.includes('no/such') ? 404 : 200);
    const hrefs = await page.$$eval('a[href], link[href]', (as) => as.map((a) => a.href));
    for (const href of new Set(hrefs)) {
      const url = new URL(href);
      if (url.origin !== origin || url.pathname.includes('no/such')) continue; // the skip link
      const target = await page.request.get(url.origin + url.pathname);
      assert.equal(target.status(), 200, `${from} links to ${url.pathname}`);
      if (url.hash) assert.ok((await target.text()).includes(`id="${url.hash.slice(1)}"`), href);
    }
  }
  assert.equal(await page.textContent('h1'), 'This one didn’t get through.');
  await close();
});
