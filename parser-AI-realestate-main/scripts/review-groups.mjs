import { chromium } from 'playwright';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';

// Human-in-the-loop utility: opens only URLs explicitly provided by the user.
// It does not log in, inspect page content, fill fields, click buttons, or post.
const filename = process.argv[2];
if (!filename) {
  console.error('Usage: npm run groups:review -- ./groups.json');
  process.exit(2);
}
const groups = JSON.parse(await readFile(filename, 'utf8'));
if (!Array.isArray(groups)) throw new Error('Input must be a JSON array.');
const targets = groups.filter((item) => item && typeof item.url === 'string' && item.url.trim());
if (!targets.length) throw new Error('No explicit group URLs found. Add a "url" field after manually verifying each group.');
for (const item of targets) {
  const url = new URL(item.url);
  const allowed = url.protocol === 'https:' && ['facebook.com', 'www.facebook.com', 'm.facebook.com', 't.me', 'telegram.me'].includes(url.hostname);
  if (!allowed) throw new Error(`Refusing unsupported URL: ${item.url}`);
}
const browser = await chromium.launch({ headless: false });
try {
  const page = await browser.newPage();
  for (const [index, item] of targets.entries()) {
    console.log(`\n[${index + 1}/${targets.length}] ${item.name || item.url}`);
    await page.goto(item.url, { waitUntil: 'domcontentloaded' });
    console.log('Review the community and its rules in the visible browser. No page actions are automated.');
    if (index < targets.length - 1) {
      process.stdout.write('Press Enter in this terminal to open the next URL, or Ctrl+C to stop. ');
      await new Promise((resolve) => process.stdin.once('data', resolve));
    }
  }
  console.log('\nReview complete. Publish manually only if the rules explicitly permit it.');
  await new Promise((resolve) => process.stdin.once('data', resolve));
} finally {
  await browser.close();
}
