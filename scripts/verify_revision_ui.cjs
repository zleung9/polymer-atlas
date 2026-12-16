// Run with playwright-core and Chrome against a loopback tunnel to atlas-stage.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');

async function verify() {
  const origin = new URL(process.argv[2]);
  assert.equal(origin.hostname, '127.0.0.1');
  const slug = process.argv[3];
  assert.match(slug, /^smoke-[0-9a-f]+-1$/);
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.setDefaultTimeout(10000);
    for (const width of [390, 1440]) {
      await page.setViewportSize({ width, height: 920 });
      await page.goto(new URL(`/dataset/${slug}?tab=versions`, origin).href);
      const panel = page.getByRole('region', {name: '版本对比'});
      await panel.getByText('新增 3 个文件').waitFor();
      await panel.getByRole('button', {name:'查看差异'}).click();
      const item = panel.getByRole('link', {name:/raw\.xyz/});
      await item.waitFor();
      const href = await item.getAttribute('href');
      assert.equal(new URL(href, origin).searchParams.get('revision'), '2');
      await panel.getByRole('button', {name:'交换版本'}).click();
      await panel.getByText('移除 3 个文件').waitFor();
      assert.equal(await item.getAttribute('href'), href);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
      await item.click();
      await page.waitForURL(url => url.searchParams.get('tab') === 'files' && url.searchParams.get('revision') === '2');
      await page.getByRole('dialog').getByText(/raw\.xyz/).first().waitFor();
      console.log(`PASS ${width}px: comparison, reverse direction and file preview`);
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

verify().catch(error => { console.error(error.message); process.exitCode = 1; });
