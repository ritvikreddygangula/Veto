// The docs section of the built site, in a real browser. Run `npm run build` first.
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { axe, docs, startSite } from './harness.mjs';

let site;
before(async () => { site = await startSite(); });
after(async () => { await site?.stop(); });

const pages = docs.groups.flatMap((g) => g.items.map((i) => i.href)).filter((h) => h.startsWith('/docs/'));

test('there is a docs home and the nav says so', async () => {
  assert.ok(pages.includes('/docs/'));
  const { page, close } = await site.open('/');
  assert.equal(await page.locator('.top__nav a', { hasText: 'Docs' }).count(), 1);
  await close();
});

test('every docs page has one heading, a marked place in the sidebar, and nothing broken', async () => {
  for (const path of pages) {
    const { page, problems, status, close } = await site.open(path);
    assert.equal(status, 200, path);
    assert.equal(await page.locator('h1').count(), 1, `${path} h1`);
    const links = await page.locator('nav[aria-label="Docs"] a').evaluateAll((as) => as.map((a) => a.getAttribute('href')));
    for (const g of docs.groups) for (const i of g.items) assert.ok(links.includes(i.href), `${path} sidebar lacks ${i.href}`);
    assert.equal(await page.locator('nav[aria-label="Docs"] a[aria-current="page"]').count(), 1, `${path} current`);
    assert.deepEqual(problems, [], path);
    await close();
  }
});

test('the sidebar is reachable from the keyboard', async () => {
  const { page, close } = await site.open('/docs/');
  let reached = false;
  for (let i = 0; i < 25 && !reached; i++) {
    await page.keyboard.press('Tab');
    reached = await page.evaluate(() => !!document.activeElement?.closest('nav[aria-label="Docs"]'));
  }
  assert.ok(reached, 'Tab never reaches the docs sidebar');
  await close();
});

test('docs pages read without JavaScript and do not scroll sideways on a phone', async () => {
  for (const path of pages) {
    const off = await site.open(path, { javaScriptEnabled: false });
    assert.equal(await off.page.locator('h1').isVisible(), true, `${path} without JS`);
    await off.close();
    for (const width of [360, 390, 800]) {
      const { page, close } = await site.open(path, { viewport: { width, height: 800 } });
      const over = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      assert.ok(over <= 0, `${path} scrolls sideways by ${over}px at ${width}px`);
      await close();
    }
  }
});

test('docs pages pass the accessibility checks in both themes', async () => {
  for (const colorScheme of ['light', 'dark']) {
    for (const path of pages) {
      const { page, close } = await site.open(path, { colorScheme });
      await page.addScriptTag({ content: axe });
      const bad = await page.evaluate(async () => {
        const r = await window.axe.run(document);
        return r.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).flatMap((v) => v.nodes.map((n) => `${v.id} ${n.target.join(' ')}`));
      });
      assert.deepEqual(bad, [], `${colorScheme} ${path}`);
      await close();
    }
  }
});

test('the quickstart shows exactly the blocks CI runs', async () => {
  const { readFile } = await import('node:fs/promises');
  const quick = JSON.parse(await readFile(new URL('../src/data/quickstart.json', import.meta.url), 'utf8'));
  const want = quick.steps.flatMap((s) => s.blocks.map((b) => b.code.trim()));
  const { page, close } = await site.open('/start/');
  const shown = await page.locator('.steps pre').evaluateAll((pres) => pres.map((p) => p.innerText.replace(/\n$/, '').trim()));
  assert.deepEqual(shown.map((t) => t.replace(/\s+/g, ' ')), want.map((t) => t.replace(/\s+/g, ' ')));
  await close();
});

test('the numbers page shows the source tables, their commands and their caveats', async () => {
  const data = JSON.parse((await import('node:fs')).readFileSync(new URL('../src/generated/veto.json', import.meta.url), 'utf8')).numbers;
  const { page, problems, status, close } = await site.open('/numbers/');
  assert.equal(status, 200);
  assert.equal(await page.locator('h1').count(), 1);
  const tables = page.locator('.numbers table');
  assert.equal(await tables.count(), 3);
  for (const [i, t] of [data.engine.table, data.load.table, data.eval.gaps].entries()) {
    assert.equal(await tables.nth(i).locator('tbody tr').count(), t.rows.length);
    assert.equal(await tables.nth(i).locator('thead th').count(), t.head.length);
  }
  const text = await page.locator('.numbers').innerText();
  for (const c of [data.engine.command, data.load.command, data.eval.command]) assert.ok(text.includes(c), c);
  for (const c of data.load.caveats) assert.ok(text.includes(c.slice(0, 60)), c);
  assert.deepEqual(problems, []);
  await close();
});

test('the numbers page does not scroll sideways, and passes axe in both themes', async () => {
  for (const width of [360, 390, 800, 1280]) {
    const { page, close } = await site.open('/numbers/', { viewport: { width, height: 800 } });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true, `${width}`);
    await close();
  }
  for (const scheme of ['light', 'dark']) {
    const { page, close } = await site.open('/numbers/', { colorScheme: scheme });
    await page.addScriptTag({ content: axe });
    const bad = await page.evaluate(async () => {
      const r = await window.axe.run(document);
      return r.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).flatMap((v) => v.nodes.map((x) => `${v.id} ${x.target.join(' ')}`));
    });
    assert.deepEqual(bad, [], scheme);
    await close();
  }
});
