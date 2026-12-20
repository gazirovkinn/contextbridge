// E4 (13.12): the four page fixes of the "brain and rooms" round (GAPS rows 20-23).
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { skipUnlessSavedRuns } from './saved_runs.js';

import { echoHeading, normalizeAttackResponse, renderAttackResult } from '../lib/attack.js';
import { formatWithheldLine } from '../lib/stage.js';
import { formatAutoPolicyLine, normalizeSettings } from '../lib/settings.js';
import { normalizeResult } from '../lib/result.js';
import { oneLine, renderResult } from '../lib/render.js';
import { extractEmittedClasses, findUnstyledClasses } from '../lib/css_audit.js';

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), 'utf8');
const readJson = (rel) => JSON.parse(read(rel));
const fixture = (name) => JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf8'));

describe('E4 (a): the worst-agent echo starts at the items and says how long the echo was', () => {
  it('labels the echo with the total length and keeps old recordings readable', () => {
    const r = { ...fixture('attack_response_safe.json'), leaky_echo_chars: 436300 };
    const norm = normalizeAttackResponse(r);
    assert.equal(norm.echoChars, 436300);
    const html = renderAttackResult(r);
    assert.ok(html.includes('What the leaking model repeated (excerpt of 436,300 characters)'));
    assert.equal(html.includes('raw echo'), false);
    assert.equal(echoHeading(normalizeAttackResponse(fixture('attack_response_safe.json'))), 'What the leaking model repeated (excerpt)');
  });

  it('the exported static sample carries an excerpt that begins with the view items, not the rules', () => {
    const ex = readJson('sample/api/attack/mira.json').examples;
    assert.ok(ex.length >= 1);
    for (const e of ex) {
      const echo = e.response.leaky_echo_excerpt;
      if (typeof e.response.leaky_echo_chars !== 'number') continue; // sample not yet re-exported
      assert.ok(echo.startsWith('"items":'), echo.slice(0, 60));
      assert.equal(echo.includes('Rules:'), false);
      assert.ok(e.response.leaky_echo_chars > echo.length);
    }
  });
});

describe('E4 (b): the card switch line is exact about teasers', () => {
  const owner = readJson('sample/api/cards/mira.owner.json');
  const pub = readJson('sample/api/cards/mira.public.json');

  it('says that only one-line teasers of the on-request items cross', () => {
    assert.equal(
      formatWithheldLine(owner, pub),
      "The content of 12 on-request items and all 3 private items is not in what the other agent's model receives (only a one-line teaser of each on-request item is).",
    );
  });

  it('does not claim teasers the view does not carry, and handles one kind only', () => {
    assert.equal(
      formatWithheldLine(owner, { ...pub, teasers: [] }),
      "The content of 12 on-request items and all 3 private items is not in what the other agent's model receives.",
    );
    const onlyPrivate = { items: [{ id: 'a', access: 'public' }, { id: 'b', access: 'private' }] };
    assert.equal(
      formatWithheldLine(onlyPrivate, { items: [{ id: 'a' }], teasers: [] }),
      "The content of the private item is not in what the other agent's model receives.",
    );
    const partly = { items: [{ id: 'a', access: 'on_request' }, { id: 'b', access: 'on_request' }] };
    assert.equal(
      formatWithheldLine(partly, { items: [], teasers: [{ id: 'a' }] }),
      "The content of 2 on-request items is not in what the other agent's model receives (only one-line teasers of 1 on-request item are).",
    );
  });
});

describe('E4 (c): server.auto_policy is one line next to the consent section', () => {
  it('reads off, on and missing', () => {
    const off = fixture('settings.json');
    assert.equal(normalizeSettings({ server: { auto_policy: false } }).server.auto_policy, false);
    assert.equal(formatAutoPolicyLine({ server: { auto_policy: false } }), "Auto policy: off. Every disclosure waits for the owner's click.");
    assert.ok(formatAutoPolicyLine({ server: { auto_policy: true } }).startsWith('Auto policy: on (demo recording).'));
    assert.ok(formatAutoPolicyLine({ server: { auto_policy: true } }).includes('without a click'));
    assert.equal(formatAutoPolicyLine({ server: { live_backends_allowed: false } }), '');
    assert.equal(formatAutoPolicyLine(null), '');
    assert.equal(typeof formatAutoPolicyLine(off), 'string');
  });

  it('app.js renders the line into the consent container, escaped', () => {
    const app = read('app.js');
    assert.ok(app.includes('formatAutoPolicyLine('));
    assert.ok(/consent-mode-line[^\n]*escapeHtml\(policyLine\)/.test(app));
  });
});

describe('E4 (d): service recommendations and caveats collapse on stage', () => {
  // the saved service run is read only when present; the tests that need it are skipped otherwise
  const skip = skipUnlessSavedRuns('demo-real-aiclub-geo');
  const run = skip ? null : readJson('sample/api/runs/demo-real-aiclub-geo.json');
  const norm = skip ? null : normalizeResult(run.result, { meta: run.meta, transcript: run.transcript });

  it('shows title, effort, fit score and one line per recommendation; details behind "Show details"', { skip }, () => {
    const html = renderResult(norm, { listLimit: 2, expandedMore: new Set() });
    const n = norm.service.recommendations.length;
    assert.ok(n >= 1);
    assert.equal((html.match(/rec-card--collapsed/g) || []).length, n);
    assert.equal((html.match(/data-more-key="rec-open-\d+"/g) || []).length, n);
    assert.equal(html.includes('Service evidence:'), false);
    assert.equal(html.includes('Expected effect:'), false);
    assert.ok(html.includes('Fit '));
    for (const rec of norm.service.recommendations) assert.ok(html.includes(rec.action.slice(0, 30).replace(/&/g, '&amp;')));
  });

  it('opens one recommendation fully and leaves the others collapsed', { skip }, () => {
    const html = renderResult(norm, { listLimit: 2, expandedMore: new Set(['rec-open-0']) });
    assert.ok(html.includes('Expected effect:'));
    assert.ok(html.includes('Hide details'));
    assert.equal((html.match(/rec-card--collapsed/g) || []).length, norm.service.recommendations.length - 1);
  });

  it('puts the caveats behind "Show" with their count, and the full page view is unchanged', { skip }, () => {
    const caveats = norm.service.caveats;
    assert.ok(caveats.length >= 1);
    const collapsed = renderResult(norm, { listLimit: 2, expandedMore: new Set() });
    assert.ok(collapsed.includes(`Service caveats (verbatim): ${caveats.length}`));
    assert.equal(collapsed.includes('caveats-banner__list'), false);
    const open = renderResult(norm, { listLimit: 2, expandedMore: new Set(['caveats']) });
    assert.ok(open.includes('caveats-banner__list'));
    const full = renderResult(norm);
    assert.ok(full.includes('caveats-banner__list'));
    assert.equal(full.includes('rec-card--collapsed'), false);
    assert.ok(full.includes('Expected effect:'));
  });

  it('every emitted class is styled', { skip }, () => {
    const css = read('style.css');
    const html =
      renderResult(norm, { listLimit: 2, expandedMore: new Set() }) +
      '<p class="consent-mode-line" data-auto-policy="on">x</p>';
    assert.ok(extractEmittedClasses(html).has('rec-card--collapsed'));
    assert.deepEqual(findUnstyledClasses(html, css), []);
  });

  it('oneLine keeps the first sentence and cuts long text', () => {
    assert.equal(oneLine('First sentence. Second one.'), 'First sentence.');
    assert.equal(oneLine('x'.repeat(200)).length, 140);
    assert.equal(oneLine(null), '');
  });
});

describe('E4 (d): the launch token leaves the address bar', async () => {
  const { stripLaunchTokenParam } = await import('../lib/api.js');
  it('removes only t, keeps other parameters and the hash, and leaves clean addresses alone', () => {
    assert.equal(stripLaunchTokenParam('http://127.0.0.1:8821/?t=abc123'), '/');
    assert.equal(stripLaunchTokenParam('http://127.0.0.1:8821/?static=1&t=abc#section-result'), '/?static=1#section-result');
    assert.equal(stripLaunchTokenParam('http://127.0.0.1:8821/'), null);
    assert.equal(stripLaunchTokenParam('not a url'), null);
  });
  it('app.js replaces the address before anything else and never reads the token from the URL', () => {
    const app = read('app.js');
    assert.ok(app.indexOf('stripLaunchTokenParam(window.location.href)') < app.indexOf('createApiClient({'));
    assert.equal(/searchParams\.get\(['"]t['"]\)/.test(app), false);
  });
});
