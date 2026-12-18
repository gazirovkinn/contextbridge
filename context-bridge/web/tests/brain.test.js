// F4: "Second brain" section: rendering (unknown state, escaping), views, CSS coverage, API client routes.
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
  BRAIN_IDS, BRAIN_VIEW_NOTES, brainIdFor, normalizeBrainAnswer, normalizeBrainStatus, renderBrainAnswer,
  renderBrainPanel, renderBrainSummary,
} from '../lib/brain.js';
import { createApiClient } from '../lib/api.js';
import { findUnstyledClasses } from '../lib/css_audit.js';

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), 'utf8');
const TOKEN = 'brain-test-token-0123456789';

const status = {
  id: 'mira', owner: { id: 'mira', kind: 'person', display_name: 'Mira <b>Kovacs</b>' }, privacy_mode: 'all',
  built_at: '2026-12-13T20:10:47Z',
  sources: [
    { name: 'notes', kind: 'notes', documents: 9, chunks: 20, private_chunks: 5, first_date: '2026-05-01', last_date: '2026-12-01' },
    { name: 'interview', kind: 'interview', documents: 1, chunks: 2, private_chunks: 0, first_date: null, last_date: null, self_reported: true },
  ],
  counts: { chunks: 22, askable: 17, private: 5, by_group: { owner: 5, special: 2, pending: 0 }, special_by_category: { health: 1, money: 1 } },
};

function recordingFetch(answer) {
  const calls = [];
  const f = async (url, init) => {
    calls.push({ url, init });
    const { status: st = 200, body = {} } = answer(url, init) || {};
    return { ok: st >= 200 && st < 300, status: st, json: async () => body };
  };
  f.calls = calls;
  return f;
}

describe('second brain: rendering', () => {
  it('summary shows sources with counts and dates, askable against private, and the privacy mode, escaped', () => {
    const html = renderBrainSummary(normalizeBrainStatus(status));
    assert.ok(html.includes('askable in rooms: 17 of 22'));
    assert.ok(html.includes('private: 5'));
    assert.ok(html.includes('<code>all</code>'));
    assert.ok(html.includes('2026-05-01 … 2026-12-01'));
    assert.ok(html.includes('health 1, money 1'));
    assert.ok(html.includes('self-reported'));
    assert.ok(html.includes('Mira &lt;b&gt;Kovacs&lt;/b&gt;'));
    assert.equal(html.includes('<b>Kovacs'), false);
  });

  it('unknown is a first-class state: badge, no evidence list, confidence 0 wording', () => {
    const ans = normalizeBrainAnswer({ view: 'room', answer: "The owner's data does not show this.", evidence: [], confidence: 0, unknown: true });
    const html = renderBrainAnswer(ans);
    assert.ok(html.includes('data-brain-state="unknown"'));
    assert.ok(html.includes('>unknown<'));
    assert.ok(html.includes('The owner&#39;s data does not show this.') || html.includes('The owner&#x27;s data'));
    assert.equal(html.includes('brain-evidence'), false);
  });

  it('an answer without surviving evidence is shown as unknown even if the flag says otherwise', () => {
    const ans = normalizeBrainAnswer({ answer: 'made up', evidence: [], confidence: 0.9, unknown: false });
    assert.equal(ans.unknown, true);
    assert.ok(renderBrainAnswer(ans).includes('data-brain-state="unknown"'));
  });

  it('answered: confidence, refs and quotes, with quotes and markup in quotes escaped', () => {
    const ans = normalizeBrainAnswer({
      view: 'owner', answer: 'She said "yes" <img src=x onerror=alert(1)>', confidence: 0.75, unknown: false,
      evidence: [{ ref: 'br:notes:1a2b3c4d', quote: 'I wrote "GEO" panel & <script>x</script> it\'s done' }],
    });
    const html = renderBrainAnswer(ans);
    assert.ok(html.includes('confidence 0.75'));
    assert.ok(html.includes('<code class="brain-ref">br:notes:1a2b3c4d</code>'));
    assert.ok(html.includes('&quot;GEO&quot;') && html.includes('&amp;') && html.includes('&lt;script&gt;'));
    assert.equal(html.includes('<script>'), false);
    assert.equal(html.includes('<img'), false);
    assert.ok(html.includes('data-brain-state="answered"'));
  });

  it('room view says in one line that private material is absent; owner view says it is included', () => {
    const room = renderBrainPanel({ id: 'mira', status: normalizeBrainStatus(status), view: 'room' });
    assert.ok(room.includes(BRAIN_VIEW_NOTES.room));
    assert.ok(room.includes('private material is absent'));
    assert.ok(room.includes('data-view="room" aria-pressed="true"'));
    const owner = renderBrainPanel({ id: 'mira', status: normalizeBrainStatus(status), view: 'owner' });
    assert.ok(owner.includes('private notes included'));
    assert.ok(owner.includes('data-view="owner" aria-pressed="true"'));
    assert.ok(owner.includes('maxlength="2000"'));
  });

  it('question text with quotes is escaped inside the textarea; unavailable text replaces the panel', () => {
    const html = renderBrainPanel({ id: 'mira', question: '</textarea><b>"x"</b>' });
    assert.equal(html.includes('</textarea><b>'), false);
    assert.ok(html.includes('&lt;/textarea&gt;'));
    assert.ok(renderBrainPanel({ unavailable: 'needs `cb web`' }).includes('needs `cb web`'));
  });

  it('the four fictional brains only; a persona without a brain gets the first one', () => {
    assert.deepEqual([...BRAIN_IDS], ['mira', 'jonas', 'leila', 'aiclub']);
    assert.equal(brainIdFor('leila'), 'leila');
    assert.equal(brainIdFor('tomas'), 'mira');
    assert.equal(normalizeBrainStatus(null), null);
  });

  it('every emitted class is styled', () => {
    const css = read('style.css');
    const html = renderBrainPanel({ id: 'mira', status: normalizeBrainStatus(status), view: 'room', error: 'e',
      answer: normalizeBrainAnswer({ answer: 'a', evidence: [{ ref: 'br:x:1', quote: 'q' }], confidence: 0.5 }) })
      + renderBrainAnswer(normalizeBrainAnswer({ unknown: true }));
    assert.deepEqual(findUnstyledClasses(html, css), []);
  });

  it('the section starts hidden and the nav toggle starts collapsed', () => {
    const page = read('index.html');
    assert.ok(/<section id="section-brain" class="stage-section" hidden>/.test(page));
    assert.ok(page.includes('id="nav-brain-toggle"') && page.includes('aria-expanded="false"'));
  });
});

describe('second brain: API client', () => {
  it('status and ask go to the brain endpoints with the token header, never in the URL', async () => {
    const fetchImpl = recordingFetch((url) => (url.endsWith('/ask')
      ? { body: { view: 'room', answer: 'x', evidence: [], unknown: true, confidence: 0 } } : { body: status }));
    const client = createApiClient({ fetchImpl, token: TOKEN });
    const st = await client.getBrainStatus('mira');
    assert.equal(st.available, true);
    assert.equal(fetchImpl.calls[0].url, '/api/brain/mira');
    assert.equal(fetchImpl.calls[0].init.headers['X-CB-Token'], TOKEN);
    await client.askBrain('mira', 'q'.repeat(2500), 'owner');
    const call = fetchImpl.calls[1];
    assert.equal(call.url, '/api/brain/mira/ask');
    assert.equal(call.init.method, 'POST');
    assert.equal(call.init.headers['X-CB-Token'], TOKEN);
    const body = JSON.parse(call.init.body);
    assert.equal(body.question.length, 2000);
    assert.equal(body.view, 'owner');
    assert.equal(Object.keys(body).sort().join(','), 'question,view');
    assert.equal(fetchImpl.calls.some((c) => c.url.includes(TOKEN)), false);
  });

  it('static mode and a missing endpoint say unavailable instead of failing', async () => {
    const staticClient = createApiClient({ fetchImpl: recordingFetch(() => ({ status: 404 })), staticMode: true });
    assert.equal((await staticClient.getBrainStatus('mira')).available, false);
    assert.equal((await staticClient.askBrain('mira', 'q', 'room')).available, false);
    const live = createApiClient({ fetchImpl: recordingFetch(() => ({ status: 404 })), token: TOKEN });
    assert.equal((await live.getBrainStatus('tomas')).available, false);
  });
});
