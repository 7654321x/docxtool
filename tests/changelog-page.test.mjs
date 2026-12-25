import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const site = join(root, 'src/frontend/site');
const legacyHtml = await readFile(join(site, 'changelog.html'), 'utf8');
const downloadHtml = await readFile(join(site, 'download.html'), 'utf8');
const releaseJson = JSON.parse(await readFile(join(site, 'data/changelog.json'), 'utf8'));
const siteJs = await readFile(join(site, 'assets/site.js'), 'utf8');

test('legacy changelog route redirects to latest updates inside the client download page', () => {
  const redirects = [];
  const script = legacyHtml.match(/<script>([\s\S]*?)<\/script>/);
  assert.ok(script);
  vm.runInNewContext(script[1], { location: { replace: target => redirects.push(target) } });
  assert.deepEqual(redirects, ['/download#latest-updates']);
  assert.match(legacyHtml, /href="\/download#latest-updates"/);
  assert.doesNotMatch(legacyHtml, /cl-timeline|clVersionList|clDetail/);
});

test('download page shows latest public update only while retaining all history as data', () => {
  assert.match(downloadHtml, /id="latest-updates"/);
  assert.match(downloadHtml, /id="latestChangelog"/);
  assert.doesNotMatch(downloadHtml, /href="\/changelog"/);
  assert.match(downloadHtml, /const latest=releaseData\.versions\[0\]/);
  assert.ok(releaseJson.versions.length >= 1);
  assert.equal(releaseJson.versions.find(version => version.version === '7.0.1')?.displayVersion, '7.0');
});

test('canonical public release-data loader continues to filter empty notes without deleting history', async () => {
  const context = {
    document: { readyState: 'loading', addEventListener() {} },
    window: { location: { pathname: '/download' } },
    fetch: async () => ({ ok: true, json: async () => ({
      currentVersion: { version: '7.0.3', date: '2026-11-21' },
      versions: [
        { version: '7.0', content: ['用户可见的更新'] },
        { version: '6.0', content: [' '] },
      ],
    }) }),
  };
  context.globalThis = context;
  vm.runInNewContext(siteJs, context);
  const data = await context.window.DocxToolSite.loadReleaseData();
  assert.equal(data.versions.length, 1);
  assert.equal(data.versions[0].version, '7.0');
  assert.equal(data.currentVersion.version, '7.0.3');
});
