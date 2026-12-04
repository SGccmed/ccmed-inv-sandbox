// Real-browser check: signs in as each test account and saves full-page screenshots of the main pages,
// plus a live check that the Start/End -> Total hours box and the ☆ Favorite button work.
// Usage: node screenshots.js <base url, e.g. http://127.0.0.1:5000> <output folder>
// Needs Playwright with Chromium, and a running app with a throwaway demo database. The accounts come from
// environment variables set by `python testkit.py <app folder> <demo database>` (random names and password each
// time) — see README.md "Browser check". No usernames or passwords are kept in this file.
const { chromium } = require('playwright');
const [base, out] = process.argv.slice(2);
if (!base || !out) { console.log('Usage: node screenshots.js <base url> <output folder>'); process.exit(2); }
const env = name => {
  if (!process.env[name]) { console.log(`Missing ${name}: run "python testkit.py <app folder> <demo database>" first.`); process.exit(2); }
  return process.env[name];
};
const ACCOUNTS = { superadmin: env('TEST_SA_USER'), sales: env('TEST_SALES_USER'), tech: env('TEST_TECH_USER') };
const PASSWORD = env('TEST_PASSWORD');

(async () => {
  const browser = await chromium.launch();
  async function signIn(user, viewport) {
    const ctx = await browser.newContext({ viewport: viewport || { width: 1400, height: 1000 } });
    const page = await ctx.newPage();
    page.on('pageerror', e => console.log('PAGE ERROR', e.message));
    await page.goto(base + '/login');
    await page.fill('input[name=username]', user);
    await page.fill('input[name=password]', PASSWORD);
    await Promise.all([page.waitForNavigation(), page.click('button')]);
    return page;
  }
  const shots = async (page, name, paths) => {
    for (const [file, path] of paths) {
      await page.goto(base + path); await page.waitForTimeout(500);
      await page.screenshot({ path: `${out}/${name}_${file}.png`, fullPage: true });
    }
  };

  const admin = await signIn(ACCOUNTS.superadmin);
  await shots(admin, 'superadmin', [['home', '/'], ['inventory', '/inventory'], ['repair_queue', '/repairs?queue=open'],
    ['ticket', '/repairs/3'], ['cores', '/cores'], ['core', '/cores/3'], ['unit', '/unit/1'], ['clients', '/clients']]);

  const tech = await signIn(ACCOUNTS.tech);
  await shots(tech, 'technician', [['home', '/'], ['ticket', '/repairs/3'], ['core', '/cores/3']]);
  await tech.goto(base + '/repairs/3'); await tech.waitForTimeout(800);
  await tech.fill('input[name=work_start]', '09:15'); await tech.fill('input[name=work_end]', '11:00');
  console.log('Time total shows:', await tech.textContent('[data-time-total]'), '(expected 1.75 hrs)');
  await tech.click('.favbtn'); await tech.waitForTimeout(400);
  console.log('Favorite button shows:', await tech.textContent('.favbtn'), '(expected ★ Favorited)');

  const phone = await signIn(ACCOUNTS.sales, { width: 390, height: 844 });
  await shots(phone, 'phone_sales', [['home', '/'], ['ticket', '/repairs/3'], ['queue', '/repairs']]);
  await browser.close();
  console.log('Screenshots saved to', out);
})();
