// Optional browser acceptance: node tests/report_interactions.cjs /path/to/exported-report.html
// Uses Playwright Core and a local Chromium. The supplied report is copied to a temporary directory.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');

async function run() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'lda-events-'));
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM,
    args: process.env.CHROMIUM_SINGLE_PROCESS ? ['--single-process', '--disable-gpu'] : [],
  });
  try {
    const html = fs.readFileSync(process.argv[2], 'utf8');
    const identity = JSON.parse(html.match(/id="report-location">([^<]+)<\/script>/)[1]);
    const reports = path.join(dir, path.basename(identity.folder), 'Reports');
    const journal = path.join(reports, 'Processing', 'results.js');
    fs.mkdirSync(path.dirname(journal), {recursive:true});
    fs.writeFileSync(journal, 'window.npaReportResults([], []);');
    const file = path.join(reports, 'experiment.html');
    fs.writeFileSync(file, html);
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(pathToFileURL(file).href);
    const list = page.locator('#processing-log');
    const toggle = page.locator('#show-processing-log');
    const origin = await page.locator('.row.file').first().getAttribute('data-origin');
    await page.evaluate(() => { document.documentElement.dataset.experimentZone = 'America/New_York'; });
    const before = await list.locator('.process-event').count();
    await toggle.focus();
    await page.keyboard.press('Enter');
    assert.equal(await toggle.getAttribute('aria-expanded'), 'true');
    assert.equal(await list.isVisible(), true);
    if (!before) assert.equal(await list.locator('.log-empty').count(), 1);
    await page.keyboard.press('Space');
    assert.equal(await toggle.getAttribute('aria-expanded'), 'false');
    await page.locator('#processing-tab').click();
    const sample = { source: origin, origin, outputs: [] };
    const records = [
      { ...sample, id: 'qa-load', kind: 'load', action: '载入数据', time: '2026-12-05T23:58:29-05:00' },
      { ...sample, id: 'qa-step', kind: 'process', action: '低通滤波', note: 'Test observation', time: '2026-12-06T00:01:12-05:00' },
      ...['a', 'b'].map((s,i) => ({ ...sample, id: 'qa-'+s, kind:'save', action:'保存处理数据',
        outputs:i ? [s+'.h5', 'extra.h5'] : [s+'.h5'], time:'2026-12-06T00:0'+(i+2)+':15-05:00' })),
    ];
    // Write only in the temporary experiment and run the real file:// refresh twice.
    fs.writeFileSync(journal, 'window.npaReportResults('+JSON.stringify(records.slice(2))+','+JSON.stringify(records.slice(0,2))+');');
    for (let i=0; i<2; i++) {
      const loaded = page.waitForEvent('requestfinished', req => req.url().startsWith(pathToFileURL(journal).href+'?'));
      await page.locator('#npa-sync').click();
      await loaded;
    }
    const secondOutput = page.locator('#save-qa-b .output-file').nth(1);
    const uri = new URL(await secondOutput.locator('a.finder-file').getAttribute('href'));
    assert.equal(uri.searchParams.get('event'), 'qa-b');
    assert.equal(uri.searchParams.get('index'), '1');
    assert.equal(await secondOutput.locator('textarea').getAttribute('data-draft'), 'result.qa-b.1.note');
    assert.equal(await list.locator('.process-event').count(), before+4);
    assert.deepEqual(await list.locator('[id^="event-qa-"]').evaluateAll(es=>es.map(e=>e.id)),
      ['event-qa-b','event-qa-a','event-qa-step','event-qa-load']);
    assert.deepEqual(await page.locator('.trace-save[id^="save-qa-"]').evaluateAll(es=>es.map(e=>e.id)),
      ['save-qa-a','save-qa-b']);
    for (const [id, rgb, subject] of [['load','rgb(73, 97, 118)',path.posix.basename(origin)],
      ['step','rgb(130, 68, 130)','Test observation'], ['a','rgb(36, 103, 70)','a.h5']]) {
      const line = page.locator('#event-qa-'+id+' .process-line');
      assert.deepEqual(await line.evaluate(el => [
        getComputedStyle(el,'::before').backgroundColor, getComputedStyle(el.querySelector('time')).color,
        getComputedStyle(el.querySelector('.lnb-event-action')).color,
        el.querySelector('.lnb-event-body').firstElementChild.textContent
      ]), [rgb,rgb,rgb,subject]);
    }
    const days = await list.evaluate(el => {
      function heading(id) {
        let row = el.querySelector('#event-qa-'+id);
        while (row && !row.classList.contains('log-day')) row = row.previousElementSibling;
        return row?.textContent;
      }
      return ['load','step','a','b'].map(heading);
    });
    assert.ok(days[0] && days[1] && days[0] !== days[1]);
    assert.equal(days[1], days[2]);
    assert.equal(days[2], days[3]);
    const step = page.locator('#event-qa-step .process-line');
    assert.equal(await step.locator('time').textContent(), '00:01');
    await step.focus(); await page.keyboard.press('Enter');
    assert.equal(await step.getAttribute('aria-expanded'), 'true');
    assert.match(await page.locator('#step-detail-qa-step').textContent(), /00:01:12-05:00/);
    await page.locator('#event-qa-a .process-line').click();
    assert.equal(new URL(page.url()).hash, '#save-qa-a');
    await page.locator('#report-language').selectOption('en');
    assert.equal(await page.locator('#event-qa-step .lnb-event-action').textContent(), 'Low-pass filter');

    // Put the current acquisition's event at the far end of a scrollable log.
    const rawId = await page.locator('.row.file').first().getAttribute('id');
    await page.evaluate(({origin, rawId}) => {
      const others = document.querySelectorAll('.row.file')[1]?.dataset.origin || 'other.tdms';
      const records = Array.from({length:48}, (_,i) => ({
        id:'follow-'+i, kind:'save', action:'Save', time:new Date(Date.UTC(2090,0,1,0,0,i)).toISOString(),
        origin:i ? others : origin, source:i ? others : origin, outputs:['follow-'+i+'.h5'],
      }));
      window.npaReportResults(records, []);
      const raw = document.getElementById(rawId);
      raw.closest('details.pip').open = true;
      raw.scrollIntoView({block:'start'});
    }, {origin, rawId});
    await page.waitForFunction(id => document.querySelector('#experiment-panel [aria-current]')?.dataset.followTarget === id, rawId);
    await page.locator('#processing-tab').click();
    async function checkVisibleEvent(id) {
      await page.waitForFunction(id => {
        const log = document.getElementById('processing-log');
        const item = log.querySelector('[aria-current]');
        if (item?.id !== id) return false;
        const box = log.getBoundingClientRect(), row = item.getBoundingClientRect();
        return log.clientHeight > 0 && row.top >= box.top-1 && row.bottom <= box.bottom+1;
      }, id);
    }
    await checkVisibleEvent('event-follow-0');
    await page.locator('#save-follow-24').evaluate(el => el.scrollIntoView({block:'start'}));
    await checkVisibleEvent('event-follow-24');
    await page.setViewportSize({ width: 390, height: 844 });
    await toggle.click();
    assert.equal(await list.count(), 1);
    assert.equal(await page.locator('#inline-processing #processing-log').count(), 1);
    await page.locator('#processing-tab').click();
    assert.equal(await page.locator('#inline-events #processing-panel #processing-log').isVisible(), true);
    assert.deepEqual(errors, []);
    console.log('PASS desktop, narrow layout, keyboard, localization, colors, ordering, refresh and navigation');
  } finally { await browser.close(); fs.rmSync(dir, {recursive:true,force:true}); }
}
run().catch(e => {console.error(e);process.exitCode=1;});
