// Invoked only by verify_login_browser.py. stdout is the test harness control pipe.
const assert = require('node:assert/strict');
const { createInterface } = require('node:readline');
const { chromium } = require('playwright-core');
const fs = require('node:fs/promises');
const [origin, pin, ...emails] = process.argv.slice(2);
const reader = createInterface({ input: process.stdin });
const lines = reader[Symbol.asyncIterator]();
let step = 'bootstrap';

async function verify() {
  assert.match(origin, /^https:\/\/127\.0\.0\.1:\d+$/);
  assert.match(pin, /^[A-Za-z0-9+/]{43}=$/);
  const browser = await chromium.launch({channel:'chrome', headless:true,
    args:['--no-proxy-server', `--ignore-certificate-errors-spki-list=${pin}`]});
  try {
    for (const [i,email] of emails.entries()) {
      const ctx = await browser.newContext({viewport: {width: i ? 390 : 1440, height: 930}});
      const page = await ctx.newPage();
      page.setDefaultTimeout(10000);
      const failures = [];
      page.on('pageerror', () => failures.push('page error'));
      await ctx.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
      const other = await ctx.newPage();
      other.setDefaultTimeout(10000);
      await other.goto(origin+'/account');
      await other.getByText('登录后管理个人令牌').waitFor();
      step = 'request email';
      await page.goto(origin+'/login');
      await page.locator('input[type=email]').fill(email);
      await page.getByRole('button',{name:'发送验证码'}).click();
      await page.locator('.otp').waitFor();
      process.stdout.write('mail\n');
      const proof = JSON.parse((await lines.next()).value);
      step = i ? 'verification code' : 'one-time link';
      if (i) await page.locator('.otp').fill(proof.code);
      else {
        await page.goto(proof.link);
        await page.getByText('确认使用邮件中的一次性链接登录。').waitFor();
        assert.equal(new URL(page.url()).hash, '');
      }
      await page.getByRole('button',{name:'确认登录'}).click();
      await page.locator('.account').getByText(email).waitFor();
      await other.locator('.account').getByText(email).waitFor();
      const session = (await ctx.cookies()).find(c=>c.name==='__Host-atlas_session');
      assert.ok(session?.secure && session.httpOnly && session.sameSite==='Strict');
      step = 'create read token';
      await page.getByLabel('令牌名称').fill('QA client');
      await page.getByRole('button',{name:'创建令牌'}).click();
      const token = await page.getByLabel('新令牌').inputValue();
      assert.ok(token.startsWith('pat_'));
      await page.getByRole('button',{name:'已保存，关闭'}).click();
      step = 'read via session and token';
      await page.goto(origin+'/dataset/browser-test?tab=files');
      const download = page.getByRole('link',{name:'下载 qa.csv'});
      const endpoint = await download.getAttribute('href');
      const [transfer] = await Promise.all([page.waitForEvent('download'), download.click()]);
      const payload = await fs.readFile(await transfer.path(),'utf8');
      assert.equal(payload, 'polymer,Tg\nPolystyrene,370\n');
      const withToken = () => page.evaluate(async ({endpoint,token}) => {
        const r = await fetch(endpoint,{headers:{Authorization:'Bearer '+token}});
        return [r.status, r.ok ? await r.text() : ''];
      }, {endpoint, token});
      assert.deepEqual(await withToken(),[200,payload]);
      step = 'revoke and sign out';
      await page.locator('.account-link').click();
      page.once('dialog', d=>d.accept());
      await page.getByRole('button',{name:'撤销',exact:true}).click();
      await page.getByText('已撤销',{exact:true}).waitFor();
      assert.equal((await withToken())[0],401);
      await page.getByRole('button',{name:'退出登录'}).click();
      await page.waitForURL(origin+'/dataset');
      await other.getByText('登录后管理个人令牌').waitFor();
      assert.equal(await other.locator('.account').count(),0);
      assert.equal(await page.evaluate(async path=>(await fetch(path)).status,endpoint),401);
      assert.deepEqual(failures,[]);
      await ctx.close();
      process.stderr.write(`PASS ${i?'student code':'staff link'}: secure session, downloads, revocation and logout\n`);
    }
  } finally { await browser.close(); }
}
verify().catch(e=>{console.error(`Browser test failed during ${step} (${e.name})`);process.exitCode=1;})
  .finally(()=>{reader.close();process.stdin.unref();});
