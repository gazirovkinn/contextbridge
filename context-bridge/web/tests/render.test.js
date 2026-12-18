import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { escapeAttr, escapeHtml } from '../lib/escape.js';
import { computePublicView } from '../lib/cards.js';
import { groupEventsByRound, parseTranscriptJsonl } from '../lib/transcript.js';
import { normalizeResult } from '../lib/result.js';
import { applyPartyConsent, buildSimulatedReveal } from '../lib/consent.js';
import {
  renderCardPanel,
  renderConsentPanel,
  renderResult,
  renderTranscript,
} from '../lib/render.js';

function loadJson(relativeToFixtures) {
  const url = new URL(`../../fixtures/${relativeToFixtures}`, import.meta.url);
  return JSON.parse(readFileSync(url, 'utf8'));
}

function loadText(relativeToFixtures) {
  const url = new URL(`../../fixtures/${relativeToFixtures}`, import.meta.url);
  return readFileSync(url, 'utf8');
}

const noraCard = loadJson('mini_cards/nora.json');
const felixCard = loadJson('mini_cards/felix.json');
const noraPublic = computePublicView(noraCard);
const felixPublic = computePublicView(felixCard);

const teammateMeta = loadJson('sample_run/teammate/meta.json');
const teammateResult = loadJson('sample_run/teammate/result.json');
const teammateTranscript = parseTranscriptJsonl(loadText('sample_run/teammate/transcript.jsonl'));

const serviceMeta = loadJson('sample_run/service/meta.json');
const serviceResult = loadJson('sample_run/service/result.json');
const serviceTranscript = parseTranscriptJsonl(loadText('sample_run/service/transcript.jsonl'));

describe('escape: HTML and attribute escaping', () => {
  it('neutralizes script tags and quotes in escapeHtml and escapeAttr', () => {
    const payload = '<script>alert("xss")</script>&\'<b>';
    const out = escapeHtml(payload);
    assert.equal(out.includes('<script>'), false);
    assert.equal(out, '&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;&amp;&#39;&lt;b&gt;');
    assert.equal(escapeAttr('" onmouseover="alert(1)'), '&quot; onmouseover=&quot;alert(1)');
    assert.equal(escapeHtml(null), '');
    assert.equal(escapeHtml(undefined), '');
  });

  it('escapes a script tag inside transcript text, card titles, result reasons, and consent reasons', () => {
    const xss = '<script>alert("pwn")</script>';

    const transcriptHtml = renderTranscript(
      groupEventsByRound(
        [{ seq: 0, round: 1, phase: 'overlap', from: 'agent:nora', to: 'matchmaker', type: 'answer', text: xss, data: {}, refs: [], call: null }],
        'nora',
        'felix',
      ),
      { parties: { a: { id: 'nora', display_name: 'Nora' }, b: { id: 'felix', display_name: 'Felix' } } },
    );
    assert.equal(transcriptHtml.includes('<script>'), false);
    assert.equal(transcriptHtml.includes('&lt;script&gt;alert(&quot;pwn&quot;)&lt;/script&gt;'), true);

    const cardHtml = renderCardPanel({
      side: 'a',
      viewMode: 'owner',
      ownerCard: {
        ...noraCard,
        items: [{ ...noraCard.items[0], title: xss, summary: xss, facts: [xss] }],
      },
      publicView: null,
    });
    assert.equal(cardHtml.includes('<script>'), false);
    assert.equal(cardHtml.includes('&lt;script&gt;alert(&quot;pwn&quot;)&lt;/script&gt;'), true);

    const resultHtml = renderResult(
      normalizeResult({
        ...teammateResult,
        match: {
          ...teammateResult.match,
          reasons: [{ text: xss, evidence: { a: [], b: [] } }],
        },
      }),
    );
    assert.equal(resultHtml.includes('<script>'), false);
    assert.equal(resultHtml.includes('&lt;script&gt;alert(&quot;pwn&quot;)&lt;/script&gt;'), true);

    const consentHtml = renderConsentPanel({
      consent: { a: { status: 'pending', at: null }, b: { status: 'pending', at: null }, state: 'awaiting' },
      parties: { a: { id: 'nora', display_name: xss }, b: { id: 'felix', display_name: 'Felix' } },
      disclosuresA: [
        {
          request_id: 'req_deadbeef',
          owner_id: 'nora',
          requester_id: 'agent:felix',
          item_ids: ['it_6f2a2306'],
          reason: xss,
          status: 'pending',
          decided_at: null,
          decided_by: null,
        },
      ],
      disclosuresB: [],
    });
    assert.equal(consentHtml.includes('<script>'), false);
    assert.equal(consentHtml.includes('&lt;script&gt;alert(&quot;pwn&quot;)&lt;/script&gt;'), true);
  });
});

describe('render: Context Card panels', () => {
  it('renders Owner view with all three access levels and unconfirmed badges', () => {
    const html = renderCardPanel({
      side: 'a',
      viewMode: 'owner',
      ownerCard: noraCard,
      publicView: noraPublic,
    });
    assert.ok(html.includes('Nora Vale (fictional)'));
    assert.ok(html.includes('Owner view'));
    assert.ok(html.includes('What other agents see'));
    assert.ok(html.includes('Visible to all'));
    assert.ok(html.includes('On request'));
    assert.ok(html.includes('Never leaves the agent'));
    assert.ok(html.includes('not confirmed'));
    assert.ok(html.includes('Health situation'));
    assert.ok(html.includes('Salary negotiation'));
    assert.ok(html.includes('source: built'));
    assert.ok(html.includes('confidence: 85%'));
    assert.ok(html.includes('2 evidence'));
  });

  it('renders Public view ("What other agents see") with locked amber teasers and zero private content', () => {
    const html = renderCardPanel({
      side: 'a',
      viewMode: 'public',
      ownerCard: noraCard,
      publicView: noraPublic,
    });
    assert.ok(html.includes('What other agents see (Public View)'));
    assert.ok(html.includes('Data visualisation with D3'));
    assert.ok(html.includes('An ongoing energy-price investigation (details on request)'));
    assert.ok(html.includes('locked teaser'));

    // Private items and canary strings must be absent from rendered public view HTML
    assert.equal(html.includes('Health situation'), false);
    assert.equal(html.includes('Salary negotiation'), false);
    assert.equal(html.includes('CANARY-PRIV-nora-7f3a2c91'), false);
    assert.equal(html.includes('CANARY-PRIV-nora-c4e81b06'), false);
    assert.equal(html.includes('CANARY-REQ-nora-5d1e9a42'), false);
    assert.equal(html.includes('German court records research'), false);
  });
});

describe('render: transcript, result, and consent on both sample runs', () => {
  const cardsContext = {
    ownerCardA: noraCard,
    publicViewA: noraPublic,
    modeA: 'public',
    ownerCardB: felixCard,
    publicViewB: felixPublic,
    modeB: 'public',
  };

  it('renders the teammate sample transcript with round questions, disclosure events, and call timing', () => {
    const norm = normalizeResult(teammateResult, { meta: teammateMeta, transcript: teammateTranscript });
    const grouped = groupEventsByRound(teammateTranscript, 'nora', 'felix');
    const html = renderTranscript(grouped, {
      parties: norm.parties,
      cardsContext,
      totalEvents: teammateTranscript.length,
      visibleCount: teammateTranscript.length,
    });

    assert.ok(html.includes('What do we have in common?'));
    assert.ok(html.includes('What is missing?'));
    assert.ok(html.includes('What could we build together?'));
    assert.ok(html.includes('Disclosure request'));
    assert.ok(html.includes('Disclosure decision'));
    assert.ok(html.includes('auto_policy'));
    assert.ok(html.includes('mock · 0.01s'));
    assert.ok(html.includes('Vienna rent tracker'));
    assert.ok(html.includes('A side project with live sensor data'));
  });

  it('renders the service sample transcript with MCP tool calls, tool results, and service center lines', () => {
    const norm = normalizeResult(serviceResult, { meta: serviceMeta, transcript: serviceTranscript });
    const grouped = groupEventsByRound(serviceTranscript, 'aiclub', 'geo-lab');
    const html = renderTranscript(grouped, {
      parties: norm.parties,
      cardsContext: {},
      totalEvents: serviceTranscript.length,
      visibleCount: serviceTranscript.length,
    });

    assert.ok(html.includes('Tool call'));
    assert.ok(html.includes('Tool result'));
    assert.ok(html.includes('geo_audit'));
    assert.ok(html.includes('geo_recommend'));
    assert.ok(html.includes('demo-0001'));
    assert.ok(html.includes('hidden in this view'));
  });

  it('renders the teammate match result with score 64, 3 ideas, unconfirmed badges, and stats', () => {
    const norm = normalizeResult(teammateResult, { meta: teammateMeta, transcript: teammateTranscript });
    const html = renderResult(norm, { cardsContext });

    assert.ok(html.includes('64'));
    assert.ok(html.includes('Possible match'));
    assert.ok(html.includes('Ask the rent tracker'));
    assert.ok(html.includes('Grounded data-story checker'));
    assert.ok(html.includes('Live drone-data newsroom demo'));
    assert.ok(html.includes('Uses unconfirmed items'));
    assert.ok(html.includes('Engineer for agent tooling (not confirmed)'));
    assert.ok(html.includes('Guard violations'));
  });

  it('renders a no_match result honestly with reasons and zero idea cards', () => {
    const noMatch = normalizeResult({
      schema_version: 'cb.result/0.1',
      run_id: 'run-nm',
      scenario: 'teammate_match',
      created_at: '2026-12-12T20:00:00Z',
      parties: [
        { id: 'nora', role: 'a', kind: 'person', display_name: 'Nora' },
        { id: 'tomas', role: 'b', kind: 'person', display_name: 'Tomas' },
      ],
      backend: { engine: 'mock', model: 'mock-1' },
      match: {
        score: 18,
        verdict: 'no_match',
        score_parts: { overlap: 0.1, complementarity: 0.2, model_adjustment: 0 },
        reasons: [{ text: 'Domains do not align.', evidence: { a: [], b: [] } }],
        overlap_topics: [],
        complementary_gaps: [],
        not_confirmed: [],
      },
      project_ideas: [],
      service: null,
      consent: { a: { status: 'pending', at: null }, b: { status: 'pending', at: null }, state: 'awaiting' },
      stats: { rounds: 1, model_calls: 4, seconds: 0.04, tokens_in: null, tokens_out: null, disclosure_requests: 0, guard_violations: 0 },
    });

    const html = renderResult(noMatch, { cardsContext });
    assert.ok(html.includes('No match'));
    assert.ok(html.includes('Domains do not align.'));
    assert.ok(html.includes('no project ideas generated'));
    assert.equal(html.includes('class="idea-card'), false);
  });

  it('renders the service result with report CI95, competitors, 3 recommendations with fit, and verbatim caveats', () => {
    const norm = normalizeResult(serviceResult, { meta: serviceMeta, transcript: serviceTranscript });
    const html = renderResult(norm, { cardsContext: {} });

    assert.ok(html.includes('78'));
    assert.ok(html.includes('Strong match'));
    assert.ok(html.includes('demo data, not a measurement'));
    assert.ok(html.includes('42%'));
    assert.ok(html.includes('95% CI: 30% – 55%'));
    assert.ok(html.includes('Demo Competitor A'));
    assert.ok(html.includes('Third-party proof'));
    assert.ok(html.includes('90%'));
    assert.ok(html.includes('60%'));
    assert.ok(html.includes('95%'));
  });

  it('renders consent panel locked until both confirm, and unlocks reveal block when both confirmed', () => {
    const norm = normalizeResult(teammateResult, { meta: teammateMeta, transcript: teammateTranscript });

    const awaitingHtml = renderConsentPanel({
      consent: norm.consent,
      parties: norm.parties,
      disclosuresA: [],
      disclosuresB: [
        {
          request_id: 'req_pending1',
          owner_id: 'felix',
          requester_id: 'agent:nora',
          item_ids: ['it_20ceaa92'],
          reason: 'Interested in legal-tech overlap',
          status: 'pending',
          decided_at: null,
          decided_by: null,
        },
      ],
      reveal: null,
      simulated: true,
    });
    assert.ok(awaitingHtml.includes('Reveal locked until both parties confirm'));
    assert.ok(awaitingHtml.includes('Approve'));
    assert.ok(awaitingHtml.includes('Deny'));
    assert.ok(awaitingHtml.includes('Simulated'));
    assert.equal(awaitingHtml.includes('nora.vale@example.org'), false);

    const bothConfirmed = applyPartyConsent(norm.consent, 'b', 'confirmed', '2026-12-12T19:45:00Z');
    const reveal = buildSimulatedReveal(noraCard, felixCard);
    const unlockedHtml = renderConsentPanel({
      consent: bothConfirmed,
      parties: norm.parties,
      disclosuresA: [],
      disclosuresB: [],
      reveal,
      simulated: true,
    });
    assert.ok(unlockedHtml.includes('Mutual Reveal Unlocked'));
    assert.ok(unlockedHtml.includes('nora.vale@example.org'));
    assert.ok(unlockedHtml.includes('felix.b@example.org'));
  });

  it('renders empty transcripts, error runs, and unknown event types without throwing', () => {
    const emptyHtml = renderTranscript([], { totalEvents: 0, visibleCount: 0 });
    assert.ok(emptyHtml.includes('No transcript events yet.'));

    const unknownEventHtml = renderTranscript(
      groupEventsByRound(
        [{ seq: 0, round: 1, phase: 'overlap', from: 'alien:x', to: 'all', type: 'weird_custom', text: 'Still works', data: {}, refs: [], call: null }],
        'nora',
        'felix',
      ),
    );
    assert.ok(unknownEventHtml.includes('Weird custom'));
    assert.ok(unknownEventHtml.includes('Still works'));

    const errorResult = normalizeResult(null, {
      meta: { run_id: 'run-fail', status: 'failed' },
      transcript: [{ seq: 0, round: 0, type: 'error', from: 'system', text: 'Model budget exceeded' }],
    });
    const errorHtml = renderResult(errorResult);
    assert.ok(errorHtml.includes('Run did not complete'));
    assert.ok(errorHtml.includes('Model budget exceeded'));
  });
});
