const { chromium } = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async () => {
  // Keep both the browser profile and screenshot output inside the assigned project.
  fs.mkdirSync('var/browser-tmp', { recursive: true });
  process.env.TMPDIR = path.resolve('var/browser-tmp');
  const context = await chromium.launchPersistentContext(path.resolve('var/browser-profile'), {
    executablePath: process.env.BROWSER_BIN,
    headless: true,
    viewport: { width: 1200, height: 1000 },
    args: ['--disable-crash-reporter', '--disable-breakpad', '--no-first-run'],
  });
  try {
    const page = await context.newPage(),
      errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await page.goto(process.argv[2], { waitUntil: 'networkidle' });
    const status = await (await page.request.get(process.argv[2] + '/api/status')).json();
    if (status.defense_handout) {
      // Exercise the same PDF link a learner opens from the evidence library.
      const lesson = await page.request.get(
        new URL(await page.locator('#handout').getAttribute('href'), page.url()).href,
      );
      assert.equal(lesson.status(), 200);
      assert.match(lesson.headers()['content-type'], /application\/pdf/);
      assert.equal((await lesson.body()).subarray(0, 5).toString(), '%PDF-');
    }
    const out = path.join('evidence', process.env.BROWSER_EVIDENCE_CASE || 'LIVE', status.run_id);
    await page.waitForFunction(() => document.querySelector('#stock strong')?.textContent === '12');
    await page.locator('[name="quantity"]').fill('4');
    const native = status.backend === 'src.native';
    await page.locator('#transfer button').click();
    await page.waitForFunction(() => document.querySelector('#stock strong')?.textContent === '8');
    assert.deepEqual(await page.locator('#stock strong').allTextContents(), ['8', '9']);
    // Chrome exposes the running parcel animation immediately after the stock redraw.
    await page.waitForFunction(() => document.querySelector('.parcel').getAnimations().length > 0);
    const stockEvent = page
      .locator('#events td > details')
      .filter({ has: page.locator('summary', { hasText: '库存盘点 · 成功' }) })
      .first();
    await stockEvent.locator(':scope > summary').click();
    assert.match(await stockEvent.innerText(), /两仓库存/);
    await stockEvent.locator(':scope > summary').click();
    await page.getByRole('button', { name: '运行检查' }).click();
    await page.waitForFunction(
      () => document.querySelector('#verdict .headline')?.textContent === '存在合法的操作顺序',
    );
    await page.getByRole('button', { name: '终止 A 仓' }).click();
    await page.getByRole('button', { name: '重启 A 仓' }).waitFor();
    await page.getByRole('button', { name: '重启 A 仓' }).click();
    await page.waitForFunction(() => document.querySelector('#stock strong')?.textContent === '8');
    await page.selectOption('[name="mode"]', 'inventory');
    await page.getByRole('button', { name: '运行检查' }).click();
    await page.waitForFunction(
      () => document.querySelector('#verdict .headline')?.textContent === '业务回执满足库存约束',
    );
    assert.equal(await page.locator('#file-field').isVisible(), false);
    const observations = {};
    if (native) {
      // Test every value through visible controls, including the second protocol and post-crash reads.
      async function submit(form, selector, result) {
        const response = page.waitForResponse((r) => r.url().includes(selector) && r.status() === 200);
        await page
          .locator(form + ' button')
          .first()
          .click();
        const data = await (await response).json();
        if (result)
          await page
            .locator('#' + result + '[aria-busy=false] .raw')
            .last()
            .waitFor({ state: 'attached' });
        return data;
      }
      observations.as_of = (await submit('#travel', '/stock?', 'past')).value;
      assert.equal(observations.as_of, 12);
      await page.locator('#wal').click();
      await page.waitForFunction(() =>
        document.querySelector('#past').textContent.includes('最近的恢复记录'),
      );
      await page.selectOption('[name="protocol"]', 'saga');
      await page.selectOption('[name="direction"]', 'B');
      await page.locator('[name="quantity"]').fill('1');
      await submit('#transfer', '/transfers');
      await page.waitForFunction(() => document.querySelector('#stock strong')?.textContent === '9');
      observations.saga = await page.locator('#stock strong').allTextContents();
      assert.deepEqual(observations.saga, ['9', '8']);
      await page.locator('#decisions').click();
      await page.waitForFunction(() =>
        document.querySelector('#decision-result').textContent.includes('调拨完成'),
      );
      await page.selectOption('[name="source"]', 'counter');
      await page.selectOption('[name="mode"]', 'exact');
      observations.counter = (await submit('#audit', '/checks', 'verdict')).verdict;
      assert.equal(observations.counter, 'invalid');
      await page.selectOption('[name="scenario"]', 'undo_clr');
      const recovered = await submit('#probe', '/native-demo', 'probe-result');
      observations.undo = recovered.final;
      assert.deepEqual(recovered.final, [null, null]);
      const player = page.locator('#probe-result .player').first();
      await player.getByRole('button', { name: '下一步' }).click();
      assert.equal(await player.locator('.step-content h4').textContent(), '监督端确认进程退出');
      await player.getByRole('button', { name: '播放过程' }).click();
      await player.getByRole('button', { name: '暂停' }).click();
      await player.getByRole('button', { name: '上一步' }).click();
      assert.equal(await player.locator('.step-content h4').textContent(), '命中故障点');
      await page.selectOption('[name="scenario"]', 'skew');
      const skew = await submit('#probe', '/native-demo', 'probe-result');
      observations.skew = [skew.broken, skew.fixed];
      assert.deepEqual(observations.skew, [
        [0, 0],
        [0, 1],
      ]);
      await page.selectOption('[name="source"]', 'live');
      await page.selectOption('[name="mode"]', 'graph');
      observations.graph = (await submit('#audit', '/checks', 'verdict')).verdict;
      assert.equal(observations.graph, 'cycle');
      await page.selectOption('#node-filter', 'A');
      assert.equal(await page.locator('#events tr').first().locator('td').nth(1).textContent(), 'A 仓');
      await page.selectOption('#node-filter', '');
    }
    // Inspect the reader-facing proof before opening the optional raw response.
    async function replayCase(code) {
      await page.selectOption('#archive [name="case"]', code);
      const response = page.waitForResponse(
        (r) => r.url().includes('/archives?id=') && r.status() === 200,
      );
      await page.getByRole('button', { name: '复算原始记录' }).click();
      const archived = await (await response).json();
      await page.locator('#replayed[aria-busy=false] .headline').first().waitFor();
      assert.equal(await page.locator('#replayed pre:visible').count(), 0);
      assert.equal(archived.matches_saved, true);
      return archived;
    }
    await replayCase('E08');
    assert.equal(await page.locator('#replayed .interval').count(), 3);
    await replayCase('E09');
    assert.ok((await page.locator('#replayed .edge').count()) >= 2);
    await replayCase('E11');
    assert.ok((await page.locator('#replayed').innerText()).includes('命中已知异常'));
    await replayCase('E06');
    assert.ok((await page.locator('#replayed').innerText()).includes('实际刷盘'));
    const archive = await replayCase('E02');
    archive.run_id = await page.locator('#archive [name="id"]').inputValue();
    assert.equal(archive.archive_matches, true);
    const proof = page.locator('#replayed');
    await proof.getByRole('button', { name: '播放过程' }).click();
    await proof.locator('.step-content h4').filter({ hasText: '进程已退出' }).waitFor();
    await proof.getByRole('button', { name: '暂停' }).click();
    assert.ok((await proof.locator('.step-content').innerText()).includes('退出码 -9'));
    await proof.scrollIntoViewIfNeeded();
    await proof.screenshot({ path: path.join(out, 'browser-evidence.png') });
    // Read the actual archived WAL through the UI and compare all its compensation links.
    await proof.getByText('逐条查看 A 仓 WAL', { exact: true }).click();
    const clrHeading = proof.getByRole('heading', { name: '补偿如何接上上次撤销' });
    await clrHeading.waitFor();
    const fileUrl = new URL(
      await proof
        .locator('a[download]')
        .filter({ hasText: /^A 仓 WAL$/ })
        .getAttribute('href'),
      page.url(),
    );
    const savedWAL = (await (await page.request.get(fileUrl.href)).text())
      .trim()
      .split('\n')
      .map(JSON.parse);
    const expected = savedWAL
      .filter((line) => line.kind === 'CLR')
      .map((line) => [line.lsn, line.undo, line.undoNextLSN].map(String));
    assert.ok(expected.length >= 2);
    assert.deepEqual(
      await clrHeading
        .locator('..')
        .locator('tbody tr')
        .evaluateAll((rows) => rows.map((row) => Array.from(row.cells, (cell) => cell.textContent))),
      expected,
    );
    await proof.getByText('逐条查看 A 仓 WAL', { exact: true }).click();
    await proof.locator('.raw summary').last().click();
    const raw = JSON.parse(await proof.locator('.raw pre').last().textContent());
    assert.equal(raw.recomputed.case, 'E02');
    await proof.locator('.raw summary').last().click();
    await page.evaluate(() => scrollTo(0, 0));
    await page.screenshot({ path: path.join(out, 'browser-dashboard.png') });
    await page.screenshot({ path: path.join(out, 'browser-desktop.png'), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: path.join(out, 'browser-mobile.png'), fullPage: true });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.deepEqual(errors, []);
    fs.writeFileSync(
      path.join(out, 'browser-check.json'),
      JSON.stringify(
        {
          run_id: status.run_id,
          initial: [12, 5],
          quantity: 4,
          after: [8, 9],
          after_restart: [8, 9],
          register: 'valid',
          inventory: 'satisfied',
          archive_run: archive.run_id,
          archive_matches: true,
          recorded_playback: true,
          transfer_animation: true,
          compensation_links: expected.length,
          mobile_width: 390,
          horizontal_overflow: false,
          page_errors: errors,
          ...observations,
        },
        null,
        2,
      ),
    );
    console.log(out);
  } finally {
    await context.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
