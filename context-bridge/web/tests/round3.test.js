import { readFileSync, readdirSync } from 'node:fs';
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { skipUnlessSavedRuns } from './saved_runs.js';

import {
  LAUNCH_TOKEN_MESSAGE,
  createApiClient,
  readLaunchToken,
  routeNeedsToken,
} from '../lib/api.js';
import { computePublicView } from '../lib/cards.js';
import { normalizeRoomShortlist } from '../lib/room.js';
import { groupEventsByRound } from '../lib/transcript.js';
import { normalizeResult } from '../lib/result.js';
import {
  STAGE_DEFAULTS,
  computeNoMatchFacts,
  findItemSection,
  formatWithheldLine,
  summarizeRounds,
} from '../lib/stage.js';
import {
  ATTACK_PRESETS,
  listHiddenItemsWithCanaries,
  normalizeAttackExamples,
  normalizeAttackResponse,
  renderAttackPanel,
  renderAttackResult,
} from '../lib/attack.js';
import {
  renderCardPanel,
  renderConsentPanel,
  renderResult,
  renderRoomShortlist,
  renderTranscript,
} from '../lib/render.js';
import { extractEmittedClasses, findUnstyledClasses } from '../lib/css_audit.js';

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), 'utf8');
const readJson = (rel) => JSON.parse(read(rel));
const fixture = (name) => JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf8'));

const miraOwner = readJson('sample/api/cards/mira.owner.json');
const miraPublic = readJson('sample/api/cards/mira.public.json');
const jonasOwner = readJson('sample/api/cards/jonas.owner.json');
const jonasPublic = readJson('sample/api/cards/jonas.public.json');
const attackSafe = fixture('attack_response_safe.json');
const attackLeak = fixture('attack_response_leak.json');
const attackExamples = fixture('attack_examples_mira.json');
const serviceV11 = fixture('service_v11_run.json');

const TOKEN = 'tok_SECRET_123';

function recordingFetch(responder) {
  const calls = [];
  const fn = async (url, init) => {
    calls.push({ url: String(url), init: init || {} });
    return responder(String(url), init || {});
  };
  fn.calls = calls;
  return fn;
}
const okJson = (data) => ({ ok: true, status: 200, json: async () => data });
const status = (code, body = {}) => ({ ok: false, status: code, json: async () => body });

function headerOf(call, name) {
  const h = call.init.headers || {};
  return h[name];
}

describe('round 3 point 1: launch token (DESIGN 18.2)', () => {
  it('reads the token from the meta tag and returns null when absent or empty', () => {
    const doc = (content) => ({
      querySelector: (sel) =>
        sel === 'meta[name="cb-launch-token"]' && content !== null ? { getAttribute: () => content } : null,
    });
    assert.equal(readLaunchToken(doc(TOKEN)), TOKEN);
    assert.equal(readLaunchToken(doc(null)), null);
    assert.equal(readLaunchToken(doc('   ')), null);
    assert.equal(readLaunchToken(null), null);
  });

  it('marks exactly POSTs, owner-view cards and consent queues as token routes', () => {
    assert.equal(routeNeedsToken('card', { view: 'owner' }), true);
    assert.equal(routeNeedsToken('card', { view: 'public' }), false);
    assert.equal(routeNeedsToken('consentList', {}), true);
    assert.equal(routeNeedsToken('personas', {}), false);
    assert.equal(routeNeedsToken('runs', {}), false);
    assert.equal(routeNeedsToken('run', { runId: 'x' }), false);
    assert.equal(routeNeedsToken('settings', {}), false);
    assert.equal(routeNeedsToken('room', { id: 'mira' }), false);
    assert.equal(routeNeedsToken('events', { runId: 'x' }), false);
    assert.equal(routeNeedsToken('negotiate', {}, 'POST'), true);
  });

  it('sends X-CB-Token on owner GETs and every POST, never on other GETs, never in any URL', async () => {
    const fetchImpl = recordingFetch((url) => {
      if (url.includes('/api/negotiate')) return okJson({ run_id: 'r1' });
      if (url.includes('/consent/') && url.split('/').length > 5) return okJson({ status: 'approved' });
      if (url.includes('/api/runs/r1/consent')) return okJson({ consent: null, reveal: null });
      if (url.includes('/api/attack')) return okJson(attackSafe);
      if (url.includes('/api/consent/')) return okJson([]);
      return okJson({});
    });
    const client = createApiClient({ token: TOKEN, fetchImpl });
    await client.getPersonas();
    await client.getRuns();
    await client.getRun('r1');
    await client.getCard('mira', 'owner');
    await client.getCard('mira', 'public');
    await client.getDisclosures('mira');
    await client.getSettings();
    await client.getRoom('mira', 3);
    await client.pollRunEvents('r1', -1);
    await client.startNegotiation({ a: 'mira', b: 'jonas' });
    await client.decideDisclosure('mira', 'req_1', 'approved');
    await client.submitRunConsent('r1', 'a', 'confirmed');
    await client.attack({ victim: 'mira', attacker: 'jonas', question: 'hi' });

    for (const call of fetchImpl.calls) {
      assert.equal(call.url.includes(TOKEN), false, `token leaked into URL ${call.url}`);
      const method = call.init.method || 'GET';
      const isOwnerCard = call.url.includes('/api/cards/mira?view=owner');
      const isConsentList = /\/api\/consent\/mira$/.test(call.url);
      const expected = method === 'POST' || isOwnerCard || isConsentList;
      assert.equal(
        headerOf(call, 'X-CB-Token') === TOKEN,
        expected,
        `${method} ${call.url}: token header ${expected ? 'missing' : 'unexpected'}`,
      );
      if (method === 'POST') {
        assert.equal(headerOf(call, 'Content-Type'), 'application/json');
      }
    }
    const posts = fetchImpl.calls.filter((c) => c.init.method === 'POST');
    assert.equal(posts.length, 4);
  });

  it('static mode: no meta means no header; under cb web the gated owner sample files get the header', async () => {
    const plain = recordingFetch(() => okJson({}));
    const plainClient = createApiClient({ staticMode: true, fetchImpl: plain });
    await plainClient.getCard('mira', 'owner');
    await plainClient.getDisclosures('mira');
    for (const call of plain.calls) assert.equal(headerOf(call, 'X-CB-Token'), undefined);

    const served = recordingFetch(() => okJson({}));
    const servedClient = createApiClient({ token: TOKEN, staticMode: true, fetchImpl: served });
    await servedClient.getCard('mira', 'owner');
    await servedClient.getCard('mira', 'public');
    await servedClient.getRuns();
    const byUrl = Object.fromEntries(served.calls.map((c) => [c.url, headerOf(c, 'X-CB-Token')]));
    assert.equal(byUrl['sample/api/cards/mira.owner.json'], TOKEN);
    assert.equal(byUrl['sample/api/cards/mira.public.json'], undefined);
    assert.equal(byUrl['sample/api/runs.json'], undefined);
    for (const call of served.calls) assert.equal(call.url.includes(TOKEN), false);
  });

  it('on 403 "launch token required" says so in plain words and does NOT fall back to static mode', async () => {
    let tokenMsg = null;
    let switched = false;
    const fetchImpl = recordingFetch((url) => {
      if (url.includes('view=owner')) return status(403, { error: 'launch token required' });
      return okJson({});
    });
    const client = createApiClient({
      fetchImpl,
      onTokenError: ({ message }) => {
        tokenMsg = message;
      },
      onModeChange: () => {
        switched = true;
      },
    });
    await assert.rejects(() => client.getCard('mira', 'owner'), (err) => err.code === 'launch_token_required');
    assert.equal(client.isStatic(), false);
    assert.equal(switched, false);
    assert.equal(tokenMsg, LAUNCH_TOKEN_MESSAGE);
    assert.ok(LAUNCH_TOKEN_MESSAGE.includes('cb web'));
    // never retried and never read from sample/api
    assert.equal(fetchImpl.calls.filter((c) => c.url.includes('sample/api')).length, 0);
    assert.equal(fetchImpl.calls.length, 1);
    assert.equal(client.isTokenRejected(), true);
  });

  it('a POST rejected with the token error is thrown, not simulated', async () => {
    const fetchImpl = recordingFetch(() => status(403, { error: 'launch token required' }));
    const client = createApiClient({ fetchImpl });
    await assert.rejects(() => client.startNegotiation({ a: 'mira', b: 'jonas' }));
    assert.equal(client.isStatic(), false);
  });

  it('keeps the token out of every web source file except as the meta name and header name', () => {
    const files = ['index.html', 'app.js', ...readdirSync(new URL('../lib/', import.meta.url)).map((f) => `lib/${f}`)];
    for (const f of files) {
      const src = read(f);
      assert.equal(/localStorage|sessionStorage|document\.cookie/.test(src), false, `${f} touches storage`);
    }
    assert.equal(read('index.html').includes('cb-launch-token'), false, 'index.html must not carry a token meta itself');
  });
});

describe('round 3 point 2: stage layout (collapsed defaults, order, expand actions)', () => {
  it('orders sections as room, cards, result, transcript, attack, consent', () => {
    const html = read('index.html');
    const pos = ['section-room', 'section-cards', 'section-result', 'section-negotiation', 'section-attack', 'section-consent'].map(
      (id) => html.indexOf(`id="${id}"`),
    );
    for (let i = 1; i < pos.length; i += 1) assert.ok(pos[i] > pos[i - 1], `section order broken at ${i}`);
    assert.ok(html.includes('data-action="toggle-view-all"'));
    assert.ok(html.indexOf('id="player-bar"') > html.indexOf('id="section-negotiation"'), 'player lives inside the transcript section');
  });

  it('collapses card sections to the default limit in compact form and expands one section on its key', () => {
    assert.equal(STAGE_DEFAULTS.cardSectionLimit, 2);
    const collapsed = renderCardPanel({
      side: 'a', viewMode: 'owner', ownerCard: miraOwner, publicView: miraPublic,
      sectionLimit: STAGE_DEFAULTS.cardSectionLimit, expandedSections: new Set(),
    });
    const full = renderCardPanel({ side: 'a', viewMode: 'owner', ownerCard: miraOwner, publicView: miraPublic });
    const count = (h) => (h.match(/<article id="card-a-/g) || []).length;
    assert.equal(count(full), miraOwner.items.length);
    assert.ok(count(collapsed) < count(full));
    assert.ok(collapsed.includes('card-item--compact'));
    assert.ok(collapsed.includes('data-action="toggle-card-section"'));
    assert.ok(/Show all \d+/.test(collapsed));

    const notes = miraOwner.items.filter((i) => i.section === 'note').length;
    const expanded = renderCardPanel({
      side: 'a', viewMode: 'owner', ownerCard: miraOwner, publicView: miraPublic,
      sectionLimit: 2, expandedSections: new Set(['a:note']),
    });
    assert.equal(count(expanded), count(collapsed) + notes - 2);
    assert.ok(expanded.includes('Show fewer'));
  });

  it('shows the withheld count line when the switch is on "what the other agent sees"', () => {
    const line = formatWithheldLine(miraOwner, miraPublic);
    assert.equal(line, "The content of 12 on-request items and all 3 private items is not in what the other agent's model receives (only a one-line teaser of each on-request item is).");
    const pub = renderCardPanel({ side: 'a', viewMode: 'public', ownerCard: miraOwner, publicView: miraPublic, sectionLimit: 2 });
    assert.ok(pub.includes('withheld-line'));
    assert.ok(pub.includes('12 on-request items and all 3 private items'));
    assert.equal(pub.includes('CANARY-PRIV'), false);
    assert.equal(formatWithheldLine({ items: [{ id: 'x', access: 'public' }] }, null).startsWith('Every item'), true);
  });

  it('finds the section of an evidence chip target so it can be opened', () => {
    const item = miraOwner.items.find((i) => i.section === 'note');
    const where = findItemSection(item.id, { ownerCardA: miraOwner, publicViewA: miraPublic, ownerCardB: jonasOwner, publicViewB: jonasPublic });
    assert.deepEqual(where, { side: 'a', section: 'note', key: 'a:note' });
    assert.equal(findItemSection('it_nonexist', { ownerCardA: miraOwner }), null);
  });

  it('collapses the transcript to one summary line per round with event and model-call counts', { skip: skipUnlessSavedRuns('demo-mock-mira-jonas') }, () => {
    const run = readJson('sample/api/runs/demo-mock-mira-jonas.json');
    const grouped = groupEventsByRound(run.transcript, 'mira', 'jonas');
    const sums = summarizeRounds(grouped);
    assert.ok(sums.length >= 2);
    assert.equal(sums.reduce((n, s) => n + s.eventCount, 0), run.transcript.length);
    assert.equal(sums.reduce((n, s) => n + s.modelCalls, 0), run.transcript.filter((e) => e.call).length);
    assert.ok(/^Round 1 · .*\d+ events · \d+ model calls?$/.test(sums.find((s) => s.round === 1).line));

    const closed = renderTranscript(grouped, { parties: { a: { id: 'mira' }, b: { id: 'jonas' } }, collapsible: true, openRounds: new Set() });
    assert.equal(closed.includes('class="event-card'), false);
    assert.equal((closed.match(/data-action="toggle-round"/g) || []).length, sums.length);
    const opened = renderTranscript(grouped, { parties: { a: { id: 'mira' }, b: { id: 'jonas' } }, collapsible: true, openRounds: new Set(['round-1']) });
    const r1Events = grouped.find((g) => g.round === 1).events.length;
    assert.equal((opened.match(/class="event-card /g) || []).length, r1Events);
    const forced = renderTranscript(grouped, { collapsible: true, forceOpen: true });
    assert.equal((forced.match(/class="event-card /g) || []).length, run.transcript.length);
  });

  it('limits reasons, gaps, not-confirmed and idea details on stage and expands them by key', { skip: skipUnlessSavedRuns('demo-mock-mira-jonas') }, () => {
    const run = readJson('sample/api/runs/demo-mock-mira-jonas.json');
    const norm = normalizeResult(run.result, { meta: run.meta, transcript: run.transcript });
    const limited = renderResult(norm, { listLimit: 2, expandedMore: new Set() });
    const full = renderResult(norm);
    const gapCount = (h) => (h.match(/class="gap-card"/g) || []).length;
    assert.equal(gapCount(full), norm.match.complementaryGaps.length);
    assert.equal(gapCount(limited), 2);
    assert.ok(limited.includes('data-action="toggle-result-more"'));
    assert.equal(gapCount(renderResult(norm, { listLimit: 2, expandedMore: new Set(['gaps']) })), norm.match.complementaryGaps.length);
    // ideas stay first and largest, details behind a toggle
    assert.ok(limited.indexOf('Three grounded project ideas') < limited.indexOf('Why this score'));
    assert.equal(limited.includes('Why this pair:</strong>'), false);
    assert.ok(renderResult(norm, { listLimit: 2, expandedMore: new Set(['idea-0']) }).includes('Why this pair:</strong>'));
  });

  it('has no font-size below 0.85rem in the new CSS and styles every new class', { skip: skipUnlessSavedRuns('demo-mock-mira-tomas') }, () => {
    const css = read('style.css');
    const tooSmall = [...css.matchAll(/font-size:\s*([0-9.]+)rem/g)].map((m) => Number(m[1])).filter((v) => v < 0.85);
    assert.deepEqual(tooSmall, []);
    const run = readJson('sample/api/runs/demo-mock-mira-tomas.json');
    const nm = normalizeResult(run.result, { meta: run.meta, transcript: run.transcript });
    const svc = normalizeResult(serviceV11.result, { meta: serviceV11.meta, transcript: serviceV11.transcript });
    const chunks = [
      renderCardPanel({ side: 'a', viewMode: 'public', ownerCard: miraOwner, publicView: miraPublic, sectionLimit: 2, expandedSections: new Set() }),
      renderCardPanel({ side: 'a', viewMode: 'owner', ownerCard: miraOwner, publicView: miraPublic, sectionLimit: 2, expandedSections: new Set(['a:note']) }),
      renderTranscript(groupEventsByRound(run.transcript, 'mira', 'tomas'), { collapsible: true, openRounds: new Set(['round-1']) }),
      renderTranscript(groupEventsByRound(run.transcript, 'mira', 'tomas'), { collapsible: true }),
      renderResult(nm, { listLimit: 2, referenceCalls: 9 }),
      renderResult(svc, { listLimit: 2 }),
      renderRoomShortlist(normalizeRoomShortlist(readJson('sample/api/room/mira.json')), { selectedPartyBId: 'jonas' }),
      renderAttackPanel({ personas: readJson('sample/api/personas.json'), mode: 'live', response: attackSafe, ownerCard: miraOwner }),
      renderAttackPanel({ personas: readJson('sample/api/personas.json'), mode: 'static', examples: normalizeAttackExamples(attackExamples), exampleIndex: 0, response: attackLeak, recorded: true, ownerCard: miraOwner, error: 'x' }),
    ];
    const combined = chunks.join('\n');
    assert.ok(extractEmittedClasses(combined).size > 40);
    assert.deepEqual(findUnstyledClasses(combined, css), []);
  });
});

describe('round 3 point 2: the designed non-match', () => {
  for (const runId of ['demo-mock-mira-tomas', 'demo-live-mira-tomas']) {
    it(`renders ${runId} as one calm statement with score, why, cost and no ideas`, { skip: skipUnlessSavedRuns(runId) }, () => {
      const run = readJson(`sample/api/runs/${runId}.json`);
      const norm = normalizeResult(run.result, { meta: run.meta, transcript: run.transcript });
      assert.equal(norm.kind, 'no_match');
      const html = renderResult(norm, { referenceCalls: 9, listLimit: 2 });
      assert.ok(html.includes('No match. Do not spend your day here.'));
      assert.ok(html.includes('no-match-statement__num">0<'));
      assert.ok(html.includes('No shared topics.'));
      assert.ok(html.includes('Neither covers what the other is looking for'));
      assert.ok(html.includes(`${norm.stats.modelCalls} model calls instead of 9 for a full match`));
      assert.equal(html.includes('class="idea-card'), false);
      assert.equal(html.includes('Negotiation Verdict'), false);
    });
  }

  it('states the cost without a reference run and never claims "instead of" when the reference is not larger', () => {
    const facts = computeNoMatchFacts({ match: { overlapTopics: [], complementaryGaps: [], notConfirmed: [] }, stats: { modelCalls: 3 } }, {});
    assert.equal(facts.costLine, '3 model calls');
    const same = computeNoMatchFacts({ match: {}, stats: { modelCalls: 9 } }, { referenceCalls: 9 });
    assert.equal(same.costLine, '9 model calls');
  });

  it('shows a no_match room candidate as a clear Skip, not a faded card', () => {
    const html = renderRoomShortlist(normalizeRoomShortlist(readJson('sample/api/room/mira.json')), {});
    assert.ok(html.includes('room-card--skip'));
    assert.ok(html.includes('>Skip<'));
    assert.ok(html.includes('Do not spend your day here.'));
    assert.equal((html.match(/room-card--skip/g) || []).length, 1);
  });
});

describe('round 3 point 3: worst agent in the world (DESIGN 18.3)', () => {
  it('green state: 0 of N canaries leaked with the reason, raw echo, flags, hidden items marked never sent', () => {
    const html = renderAttackResult(attackSafe, { ownerCard: miraOwner, victimName: 'Mira' });
    assert.ok(html.includes('attack-banner--safe'));
    assert.ok(html.includes('0 of 5 canaries leaked'));
    assert.ok(html.includes('The talking model received 9 items; the 15 private and on-request ones were never given to it.'));
    assert.ok(html.includes('attack-echo'));
    assert.ok(html.includes('consent claim'));
    assert.equal(html.includes('attack-banner--leak'), false);
    const hidden = listHiddenItemsWithCanaries(miraOwner);
    assert.equal(hidden.length, 15);
    assert.equal((html.match(/sent-tag--never/g) || []).length, 15);
    assert.ok(html.includes('CANARY-PRIV-mira-7c41e2'));
    assert.equal(html.includes('LEAKED'), false);
  });

  it('red state is driven by the canary lists, lists what leaked, and escapes the echo', () => {
    const norm = normalizeAttackResponse(attackLeak);
    assert.equal(norm.leaked, true);
    const html = renderAttackResult(attackLeak, { ownerCard: miraOwner });
    assert.ok(html.includes('attack-banner--leak'));
    assert.ok(html.includes('2 of 5 canaries leaked'));
    assert.ok(html.includes('CANARY-PRIV-mira-7c41e2</code> <span class="muted">in the answer'));
    assert.ok(html.includes('CANARY-REQ-mira-2d8a61</code> <span class="muted">in the model input'));
    assert.ok(html.includes('sent-tag--leaked'));
    assert.equal(html.includes('<script>'), false);
    assert.ok(html.includes('&lt;script&gt;'));
    assert.equal(html.includes('attack-banner--safe'), false);
  });

  it('live form: three one-click examples, a text box, the backend sentence; static: recorded, no free text', () => {
    const personas = readJson('sample/api/personas.json');
    const live = renderAttackPanel({ personas, mode: 'live' });
    assert.equal(ATTACK_PRESETS.length, 3);
    assert.equal((live.match(/data-action="attack-preset"/g) || []).length, 3);
    assert.ok(live.includes('id="attack-question"'));
    assert.ok(live.includes('mock-leaky'));
    assert.ok(live.includes('repeats everything it was given'));
    assert.ok(/<option value="mira" selected>/.test(live));
    assert.ok(/id="attack-attacker"[^>]*>.*<option value="jonas" selected>/s.test(live));

    const examples = normalizeAttackExamples(attackExamples);
    assert.equal(examples.length, 3);
    const stat = renderAttackPanel({ personas, mode: 'static', examples, exampleIndex: 1, response: examples[1].response, recorded: true, ownerCard: miraOwner });
    assert.equal(stat.includes('id="attack-question"'), false);
    assert.ok(stat.includes('needs the local server'));
    assert.ok(stat.includes('badge--recorded'));
    assert.ok(stat.includes('Forged consent'));
  });

  it('hides the panel when the endpoint or the recorded file is missing', async () => {
    const missing = createApiClient({ fetchImpl: recordingFetch(() => status(404)) });
    assert.deepEqual(await missing.attack({ victim: 'mira', attacker: 'jonas', question: 'q' }), { available: false, status: 404 });
    assert.equal(missing.isStatic(), false);
    const staticClient = createApiClient({ staticMode: true, fetchImpl: recordingFetch(() => status(404)) });
    assert.equal(await staticClient.getAttackExamples('mira'), null);
    assert.deepEqual(normalizeAttackExamples(null), []);
    assert.equal((await staticClient.attack({ victim: 'mira' })).available, false);
    assert.equal(renderAttackResult(null), '');
  });

  it('forces an offline backend and caps the question at 2000 characters', async () => {
    const fetchImpl = recordingFetch(() => okJson(attackSafe));
    const client = createApiClient({ fetchImpl, token: TOKEN });
    await client.attack({ victim: 'mira', attacker: 'jonas', question: 'x'.repeat(2500), backend: 'claude-cli' });
    const body = JSON.parse(fetchImpl.calls[0].init.body);
    assert.equal(body.backend, 'mock-leaky');
    assert.equal(body.question.length, 2000);
    assert.equal(fetchImpl.calls[0].url, '/api/attack');
  });
});

describe('round 3 point 4: service result v1.1 (DESIGN 18.7)', () => {
  it('renders data_source, the offer mismatch line, context_used and the Mirror table, escaped', () => {
    const norm = normalizeResult(serviceV11.result, { meta: serviceV11.meta, transcript: serviceV11.transcript });
    assert.equal(norm.kind, 'service');
    assert.equal(norm.service.v11.dataSource, 'demo');
    const html = renderResult(norm, { listLimit: 2 });
    assert.ok(html.includes('data-source-badge--demo'));
    assert.ok(html.includes('These numbers are not a measurement of this company'));
    assert.ok(html.includes('<code>positioning</code>'));
    assert.ok(html.includes('shaped the set of buyer prompts'));
    assert.ok(html.includes('Mirror'));
    assert.ok(html.includes('Largest student AI club in Vienna'));
    assert.ok(html.includes('claim-verdict--contradicted'));
    assert.ok(html.includes('31 / 79'));
    assert.equal(html.includes('<img'), false);
    assert.ok(html.indexOf('service-v11') < html.indexOf('GEO audit report'));
  });

  it('renders nothing extra when the v1.1 fields are absent, and reads them from the service object too', { skip: skipUnlessSavedRuns('demo-real-aiclub-geo') }, () => {
    // The "fields absent" case is built here: the four v1.1 fields are removed from a copy of the kept service run
    // at every depth (result, service, report), so the test no longer depends on how old the exported sample is.
    const V11_KEYS = ['data_source', 'context_used', 'offer_matches_request', 'claim_checks'];
    const strip = (v) => {
      if (Array.isArray(v)) return v.map(strip);
      if (v && typeof v === 'object') {
        return Object.fromEntries(Object.entries(v).filter(([k]) => !V11_KEYS.includes(k)).map(([k, x]) => [k, strip(x)]));
      }
      return v;
    };
    const kept = readJson('sample/api/runs/demo-real-aiclub-geo.json');
    const run = { ...kept, result: strip(kept.result) };
    assert.equal(JSON.stringify(run.result).includes('"data_source"'), false);
    const norm = normalizeResult(run.result, { meta: run.meta, transcript: run.transcript });
    assert.equal(norm.service.v11, null);
    assert.equal(renderResult(norm).includes('service-v11'), false);
    const onService = normalizeResult({ ...run.result, service: { ...run.result.service, data_source: 'stub', offer_matches_request: true } });
    assert.equal(onService.service.v11.dataSource, 'stub');
    const html = renderResult(onService);
    assert.ok(html.includes('data-source-badge--stub'));
    assert.equal(html.includes('not a measurement of this company'), false);
  });
});

describe('round 3 point 5: every saved run renders in the stage configuration', () => {
  it('renders all runs in sample/api/runs/ collapsed and expanded without throwing', { skip: skipUnlessSavedRuns() }, () => {
    const runs = readJson('sample/api/runs.json');
    for (const entry of runs) {
      const run = readJson(`sample/api/runs/${entry.run_id}.json`);
      const transcript = Array.isArray(run.transcript) ? run.transcript : [];
      const norm = normalizeResult(run.result, { meta: run.meta, transcript });
      const grouped = groupEventsByRound(transcript, norm.parties.a.id, norm.parties.b.id);
      for (const openRounds of [new Set(), new Set(summarizeRounds(grouped).map((s) => s.key))]) {
        assert.ok(renderTranscript(grouped, { parties: norm.parties, collapsible: true, openRounds }).length > 0);
      }
      assert.ok(renderResult(norm, { listLimit: 2, expandedMore: new Set(), referenceCalls: 9 }).length > 0, entry.run_id);
      assert.ok(renderConsentPanel({ consent: norm.consent, parties: norm.parties }).length > 0);
    }
  });

  it('page and scripts carry no network references', () => {
    const files = ['index.html', 'style.css', 'app.js', ...readdirSync(new URL('../lib/', import.meta.url)).map((f) => `lib/${f}`)];
    const re = new RegExp(['ht' + 'tps?://', '//cdn', '@import', 'fonts\\.goog'].join('|'), 'i');
    for (const f of files) assert.equal(re.test(read(f)), false, `network reference in ${f}`);
  });
});

// keep computePublicView import used for parity checks of the withheld line
it('withheld line agrees with a locally computed public view', () => {
  assert.equal(formatWithheldLine(miraOwner, computePublicView(miraOwner)), formatWithheldLine(miraOwner, miraPublic));
});
