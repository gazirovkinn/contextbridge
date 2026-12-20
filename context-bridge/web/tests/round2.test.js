import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { skipUnlessSavedRuns } from './saved_runs.js';

import { computeEvidenceBreakdown, computePublicView } from '../lib/cards.js';
import { formatAskedWeightLine, getBackendOptions, isOfflineBackend, normalizeSettings } from '../lib/settings.js';
import { normalizeRoomShortlist } from '../lib/room.js';
import { deriveScenarioForPartyB, extractRunPartyIds, findRunForPair, formatNoSavedRunNote } from '../lib/pair.js';
import { computeScrollTargetY, createPollDeadline, createRequestTracker } from '../lib/async.js';
import { createApiClient, resolveApiPath } from '../lib/api.js';
import { extractEventFlags, groupEventsByRound, shouldClampText } from '../lib/transcript.js';
import { normalizeResult } from '../lib/result.js';
import { extractCssClasses, extractEmittedClasses, findUnstyledClasses } from '../lib/css_audit.js';
import {
  renderCardPanel,
  renderConsentPanel,
  renderEvidenceCountsHtml,
  renderRefChip,
  renderRefChipList,
  renderResult,
  renderRoomShortlist,
  renderServiceAgentCard,
  renderTranscript,
} from '../lib/render.js';

function readWebFile(relativeToWeb) {
  return readFileSync(new URL(`../${relativeToWeb}`, import.meta.url), 'utf8');
}

function readFixtureJson(relativeToFixtures) {
  return JSON.parse(readFileSync(new URL(`../../fixtures/${relativeToFixtures}`, import.meta.url), 'utf8'));
}

function readLocalTestFixture(name) {
  return JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf8'));
}

const noraCard = readFixtureJson('mini_cards/nora.json');
const felixCard = readFixtureJson('mini_cards/felix.json');
const noraPublic = computePublicView(noraCard);
const felixPublic = computePublicView(felixCard);

const settingsFixture = readLocalTestFixture('settings.json');
const settingsLiveFixture = readLocalTestFixture('settings_live.json');
const roomMiraFixture = readLocalTestFixture('room_mira.json');
const runRound2Fixture = readLocalTestFixture('run_round2.json');

describe('point 8: source type evidence breakdown, asked-only rule, basis, and settings line', () => {
  it('computes built/wrote/asked counts from evidence list and falls back to source_type when absent', () => {
    const multi = computeEvidenceBreakdown({
      source_type: 'built',
      evidence: [
        { kind: 'built' },
        { kind: 'built' },
        { kind: 'wrote' },
        { kind: 'asked' },
        { kind: 'asked' },
        { kind: 'asked' },
      ],
    });
    assert.equal(multi.built, 2);
    assert.equal(multi.wrote, 1);
    assert.equal(multi.asked, 3);
    assert.equal(multi.primaryKind, 'built');
    assert.equal(multi.askedOnly, false);
    assert.equal(multi.summaryText, 'built 2 · wrote 1 · asked 3');

    const fallbackAsked = computeEvidenceBreakdown({ source_type: 'asked', evidence: [] });
    assert.equal(fallbackAsked.asked, 1);
    assert.equal(fallbackAsked.askedOnly, true);
    assert.equal(fallbackAsked.fromFallback, true);
    assert.equal(fallbackAsked.summaryText, 'asked 1');
  });

  it('marks asked-only card items distinctly with "asked about, not shown" and renders counts', () => {
    const html = renderCardPanel({
      side: 'a',
      viewMode: 'owner',
      ownerCard: noraCard,
      publicView: noraPublic,
    });
    assert.ok(html.includes('card-item--asked-only'));
    assert.ok(html.includes('asked about, not shown'));
    assert.ok(html.includes('built 1'));
    assert.ok(html.includes('wrote 1'));
    assert.ok(html.includes('asked 1'));
    assert.ok(html.includes('source-pill--built'));
    assert.ok(html.includes('source-pill--wrote'));
    assert.ok(html.includes('source-pill--asked'));
  });

  it('normalizes and renders basis counts on reasons/gaps and asked_only_topics per party', () => {
    const norm = normalizeResult(runRound2Fixture.result, {
      meta: runRound2Fixture.meta,
      transcript: runRound2Fixture.transcript,
    });
    assert.deepEqual(norm.match.askedOnlyTopics, { a: ['storytelling', 'editing'], b: ['open-data'] });
    assert.deepEqual(norm.match.reasons[0].basis, { built: 3, wrote: 2, asked: 2 });
    assert.deepEqual(norm.match.complementaryGaps[0].basis, { built: 1, wrote: 1, asked: 0 });

    const html = renderResult(norm, {
      cardsContext: { ownerCardA: noraCard, publicViewA: noraPublic, modeA: 'owner', ownerCardB: felixCard, publicViewB: felixPublic, modeB: 'owner' },
    });
    assert.ok(html.includes('Asked-only topics'));
    assert.ok(html.includes('storytelling'));
    assert.ok(html.includes('editing'));
    assert.ok(html.includes('built 3'));
    assert.ok(html.includes('wrote 2'));
    assert.ok(html.includes('asked 2'));
  });

  it('formats asked.match_weight settings line for 1, 0, intermediate, and missing settings', () => {
    assert.equal(formatAskedWeightLine(settingsFixture), "asked counts as knowledge (owner's rule)");
    assert.equal(formatAskedWeightLine(settingsLiveFixture), 'asked counts as interest only');
    assert.equal(formatAskedWeightLine({ asked: { match_weight: 0.5 } }), 'asked match weight: 0.5');
    assert.equal(formatAskedWeightLine(null), '');
    assert.equal(formatAskedWeightLine({}), '');
  });
});

describe('point 2: stage readability, chip collapsing, result order, and long text clamping', () => {
  it('sets base type >= 18px and has no rem font-size below 0.85rem in style.css', () => {
    const css = readWebFile('style.css');
    const htmlFontMatch = css.match(/html\s*\{[^}]*font-size:\s*(\d+(?:\.\d+)?)px/);
    assert.ok(htmlFontMatch, 'html font-size in px should be declared');
    assert.ok(Number(htmlFontMatch[1]) >= 18, `Expected >= 18px, got ${htmlFontMatch[1]}px`);

    const remMatches = [...css.matchAll(/font-size:\s*([0-9.]+)rem/g)];
    assert.ok(remMatches.length > 20);
    const tooSmall = remMatches
      .map((m) => Number(m[1]))
      .filter((val) => val < 0.85);
    assert.deepEqual(tooSmall, [], `Found font-sizes below 0.85rem: ${tooSmall.join(', ')}`);
  });

  it('makes project ideas typography the largest element of Result while capping score and verdict sizes', () => {
    const css = readWebFile('style.css');
    const readSelectorRem = (selector) => {
      const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const re = new RegExp(`${escaped}\\s*\\{[^}]*font-size:\\s*([0-9.]+)rem`);
      const m = css.match(re);
      assert.ok(m, `Missing rem font-size for ${selector}`);
      return Number(m[1]);
    };

    const ideasHeading = readSelectorRem('.result-block__heading--featured');
    const ideaTitle = readSelectorRem('.idea-card__title');
    const ideaPitch = readSelectorRem('.idea-card__pitch');
    const scoreNum = readSelectorRem('.score-dial__number');
    const verdictTitle = readSelectorRem('.result-hero__title');

    assert.ok(ideasHeading >= 1.8, `Ideas heading must be >= 1.8rem, got ${ideasHeading}`);
    assert.ok(ideaTitle >= 1.5, `Idea title must be >= 1.5rem, got ${ideaTitle}`);
    assert.ok(ideaPitch >= 1.2, `Idea pitch must be >= 1.2rem, got ${ideaPitch}`);
    assert.ok(scoreNum <= 2.2, `Score numeral must be <= 2.2rem, got ${scoreNum}`);
    assert.ok(verdictTitle <= 1.4, `Verdict title must be <= 1.4rem, got ${verdictTitle}`);
    assert.ok(ideasHeading > verdictTitle, 'Ideas heading must be larger than verdict title');
    assert.ok(ideaTitle > verdictTitle, 'Idea title must be larger than verdict title');
  });

  it('collapses reference chips to the first two plus +N and expands cleanly', () => {
    const fourteenRefs = runRound2Fixture.transcript[0].refs;
    assert.equal(fourteenRefs.length, 14);

    const collapsed = renderRefChipList(fourteenRefs, {}, 'a', {
      limit: 2,
      expanded: false,
      groupKey: 'refs-ev-0',
    });
    assert.ok(collapsed.includes('it_24ee6507'));
    assert.ok(collapsed.includes('it_25e227bb'));
    assert.equal(collapsed.includes('it_7e3eaa55'), false);
    assert.ok(collapsed.includes('+12'));
    assert.ok(collapsed.includes('data-action="toggle-refs"'));

    const expanded = renderRefChipList(fourteenRefs, {}, 'a', {
      limit: 2,
      expanded: true,
      groupKey: 'refs-ev-0',
    });
    assert.ok(expanded.includes('it_00000006'));
    assert.ok(expanded.includes('Show less'));
  });

  it('orders Result as score/verdict, then three project ideas, then reasons & gaps, then not confirmed', () => {
    const norm = normalizeResult(runRound2Fixture.result, {
      meta: runRound2Fixture.meta,
      transcript: runRound2Fixture.transcript,
    });
    const html = renderResult(norm);
    const idxScore = html.indexOf('Negotiation Verdict');
    const idxIdeas = html.indexOf('Three grounded project ideas');
    const idxReasons = html.indexOf('Why this score');
    const idxGaps = html.indexOf('Complementary gaps');
    const idxNotConf = html.indexOf('Not confirmed');

    assert.ok(idxScore >= 0);
    assert.ok(idxIdeas > idxScore, 'Project ideas must follow score/verdict');
    assert.ok(idxReasons > idxIdeas, 'Reasons must come after project ideas');
    assert.ok(idxGaps > idxIdeas, 'Gaps must come after project ideas');
    assert.ok(idxNotConf > idxReasons, 'Not confirmed must come after reasons');
  });

  it('clamps long transcript answers to ~4 lines with a more/less toggle', () => {
    const longEvent = runRound2Fixture.transcript[0];
    assert.equal(shouldClampText(longEvent.text), true);
    assert.equal(shouldClampText('Short line.'), false);

    const grouped = groupEventsByRound(runRound2Fixture.transcript, 'nora', 'felix');
    const collapsedHtml = renderTranscript(grouped, {
      parties: { a: { id: 'nora', display_name: 'Nora' }, b: { id: 'felix', display_name: 'Felix' } },
    });
    assert.ok(collapsedHtml.includes('event-card__text--clamped'));
    assert.ok(collapsedHtml.includes('data-action="toggle-text"'));
    assert.ok(collapsedHtml.includes('>more</button>'));

    const expandedHtml = renderTranscript(grouped, {
      parties: { a: { id: 'nora', display_name: 'Nora' }, b: { id: 'felix', display_name: 'Felix' } },
      expandedTexts: new Set(['ev-0']),
    });
    assert.equal(expandedHtml.includes('event-card__text--clamped'), false);
    assert.ok(expandedHtml.includes('>less</button>'));
  });
});

describe('point 3: backend options and settings defaults', () => {
  it('offers only mock when settings are missing, lack server block, or disallow live backends', () => {
    for (const input of [null, undefined, {}, { asked: { match_weight: 1 } }, settingsFixture]) {
      const opts = getBackendOptions(input);
      assert.deepEqual(
        opts.backends.map((b) => b.value),
        ['mock'],
      );
      assert.equal(opts.defaultBackend, 'mock');
      assert.equal(opts.liveAllowed, false);
    }
  });

  it('offers live backends only when server.live_backends_allowed is true and honors valid default_backend', () => {
    const live = getBackendOptions(settingsLiveFixture);
    assert.deepEqual(
      live.backends.map((b) => b.value),
      ['mock', 'claude-cli'],
    );
    assert.equal(live.defaultBackend, 'mock');
    assert.equal(live.liveAllowed, true);

    const customDefault = getBackendOptions({
      server: {
        live_backends_allowed: true,
        backends: ['mock', 'claude-cli'],
        default_backend: 'claude-cli',
      },
    });
    assert.equal(customDefault.defaultBackend, 'claude-cli');

    const invalidDefault = getBackendOptions({
      server: {
        live_backends_allowed: true,
        backends: ['mock', 'claude-cli'],
        default_backend: 'nonexistent',
      },
    });
    assert.equal(invalidDefault.defaultBackend, 'mock');
    assert.ok(normalizeSettings(settingsLiveFixture));
  });

  it('offers offline mock-* backends (including mock-leaky) even when live_backends_allowed is false', () => {
    assert.equal(isOfflineBackend('mock'), true);
    assert.equal(isOfflineBackend('mock-leaky'), true);
    assert.equal(isOfflineBackend('claude-cli'), false);

    const realSettings = JSON.parse(readWebFile('sample/api/settings.json'));
    const opts = getBackendOptions(realSettings);
    assert.deepEqual(
      opts.backends.map((b) => b.value),
      ['mock', 'mock-leaky'],
    );
    assert.equal(opts.backends[0].label, 'mock (offline)');
    assert.equal(opts.backends[1].label, 'mock-leaky (offline, leaks on purpose)');
    assert.equal(opts.defaultBackend, 'mock');
    assert.equal(opts.liveAllowed, false);
  });

  it('keeps mock first, preserves server order for offline backends, and filters non-mock when live disallowed', () => {
    const opts = getBackendOptions({
      server: {
        live_backends_allowed: false,
        backends: ['mock-leaky', 'claude-cli', 'mock', 'mock-fast'],
        default_backend: 'mock-leaky',
      },
    });
    assert.deepEqual(
      opts.backends.map((b) => b.value),
      ['mock', 'mock-leaky', 'mock-fast'],
    );
    assert.equal(opts.defaultBackend, 'mock-leaky');

    const withLive = getBackendOptions({
      server: {
        live_backends_allowed: true,
        backends: ['mock', 'mock-leaky', 'claude-cli'],
        default_backend: 'mock',
      },
    });
    assert.deepEqual(
      withLive.backends.map((b) => b.value),
      ['mock', 'mock-leaky', 'claude-cli'],
    );
  });

  it('falls back to mock when server.backends lists only disallowed live backends', () => {
    const opts = getBackendOptions({
      server: {
        live_backends_allowed: false,
        backends: ['claude-cli'],
        default_backend: 'claude-cli',
      },
    });
    assert.deepEqual(
      opts.backends.map((b) => b.value),
      ['mock'],
    );
    assert.equal(opts.defaultBackend, 'mock');
  });
});

describe('point 1: step link navigation and sticky header offset', () => {
  it('computes scroll target below sticky bar without jumping to top', () => {
    assert.equal(computeScrollTargetY(1200, 400, 64, 16), 1520);
    assert.equal(computeScrollTargetY(-300, 1000, 64, 16), 620);
    assert.equal(computeScrollTargetY(10, 0, 80, 16), 0);
  });

  it('wires step links in index.html to existing section ids and keeps sticky subbar outside topbar', () => {
    const html = readWebFile('index.html');
    assert.ok(html.includes('href="#section-room"'));
    assert.ok(html.includes('href="#section-cards"'));
    assert.ok(html.includes('href="#section-negotiation"'));
    assert.ok(html.includes('href="#section-result"'));
    assert.ok(html.includes('href="#section-consent"'));
    assert.ok(html.includes('id="section-room"'));
    assert.ok(html.includes('id="section-result"'));
    assert.ok(html.includes('id="section-consent"'));
    assert.ok(html.includes('id="sticky-subbar"'));
    assert.ok(html.includes('id="nav-step-room"'));
    assert.ok(html.includes('>0. Who fits?</a>'));
  });
});

describe('point 9: room shortlist normalization, rendering, and XSS safety', () => {
  it('normalizes room_mira.json and renders ranked candidates with method line and selection state', () => {
    const norm = normalizeRoomShortlist(roomMiraFixture);
    assert.ok(norm);
    assert.equal(norm.me, 'mira');
    assert.equal(norm.seed, 7);
    assert.equal(norm.candidates.length, 3);
    assert.equal(norm.candidates[0].id, 'jonas');

    const html = renderRoomShortlist(norm, { selectedPartyBId: 'jonas' });
    assert.ok(html.includes('Jonas Brandt'));
    assert.ok(html.includes('Leila Haddad'));
    assert.ok(html.includes('Tomas Wieser'));
    assert.ok(html.includes('Covers my needs'));
    assert.ok(html.includes('I cover their needs'));
    assert.ok(html.includes('names hidden from any model'));
    assert.ok(html.includes('Selected as Party B'));
    assert.ok(html.includes('data-action="select-room-candidate"'));
  });

  it('hides room shortlist cleanly when missing/null and escapes hostile strings', () => {
    assert.equal(normalizeRoomShortlist(null), null);
    assert.equal(renderRoomShortlist(null), '');

    const hostile = normalizeRoomShortlist({
      me: 'mira',
      method: '<script>evil()</script>',
      candidates: [
        {
          id: 'evil1',
          display_name: '<img src=x onerror=alert(1)>',
          kind: 'person',
          score: 50,
          verdict: 'possible',
          overlap_topics: ['<b>topic</b>'],
          covers_my_needs: ['<script>x</script>'],
          i_cover_their_needs: [],
        },
      ],
    });
    const html = renderRoomShortlist(hostile);
    assert.equal(html.includes('<script>'), false);
    assert.equal(html.includes('<img'), false);
    assert.ok(html.includes('&lt;script&gt;evil()&lt;/script&gt;'));
  });
});

describe('fix round: pair matching, scenario derivation, and no-saved-run state', () => {
  it('extracts party ids from both array and object shapes and finds the first matching run in order', () => {
    assert.deepEqual(
      extractRunPartyIds({ parties: { a: 'mira', b: 'jonas' } }),
      { a: 'mira', b: 'jonas' },
    );
    assert.deepEqual(
      extractRunPartyIds({
        parties: [
          { id: 'jonas', role: 'b' },
          { id: 'mira', role: 'a' },
        ],
      }),
      { a: 'mira', b: 'jonas' },
    );

    const sampleList = [
      { run_id: 'first-mira-jonas', parties: { a: 'mira', b: 'jonas' } },
      {
        run_id: 'second-mira-jonas',
        parties: [
          { id: 'mira', role: 'a' },
          { id: 'jonas', role: 'b' },
        ],
      },
      {
        run_id: 'first-mira-tomas',
        parties: [
          { id: 'mira', role: 'a' },
          { id: 'tomas', role: 'b' },
        ],
      },
    ];
    assert.equal(findRunForPair(sampleList, 'mira', 'jonas')?.run_id, 'first-mira-jonas');
    assert.equal(findRunForPair(sampleList, 'mira', 'tomas')?.run_id, 'first-mira-tomas');
    assert.equal(findRunForPair(sampleList, 'tomas', 'mira'), null);

    // Verify against real exported runs.json (order-independent assertions)
    const realRuns = JSON.parse(readWebFile('sample/api/runs.json'));
    const miraJonas = findRunForPair(realRuns, 'mira', 'jonas');
    assert.ok(miraJonas);
    assert.deepEqual(extractRunPartyIds(miraJonas), { a: 'mira', b: 'jonas' });

    const miraTomas = findRunForPair(realRuns, 'mira', 'tomas');
    assert.ok(miraTomas);
    assert.deepEqual(extractRunPartyIds(miraTomas), { a: 'mira', b: 'tomas' });

    assert.equal(findRunForPair(realRuns, 'tomas', 'mira'), null);
    assert.equal(findRunForPair(realRuns, 'mira', 'aiclub'), null);
  });

  it('derives scenario from Party B kind and formats the no-saved-run note', () => {
    assert.equal(deriveScenarioForPartyB({ id: 'geo-lab', kind: 'service' }), 'service_request');
    assert.equal(deriveScenarioForPartyB({ id: 'tomas', kind: 'person' }), 'teammate_match');
    assert.equal(deriveScenarioForPartyB(null), 'teammate_match');

    assert.equal(
      formatNoSavedRunNote('Mira Kovacs', 'Tomas Wieser'),
      'No saved run for Mira Kovacs x Tomas Wieser yet. Press Start negotiation.',
    );
    assert.equal(
      formatNoSavedRunNote('Nora Vale (fictional)', 'Felix Brandt (fictional)'),
      'No saved run for Nora Vale x Felix Brandt yet. Press Start negotiation.',
    );
  });

  it('renders escaped no-saved-run note in Negotiation and Result when emptyMessage is given', () => {
    const note = formatNoSavedRunNote('Mira <script>x</script>', 'Tomas');
    const tHtml = renderTranscript([], { emptyMessage: note });
    const rHtml = renderResult(normalizeResult(null, { transcript: [] }), { emptyMessage: note });

    assert.equal(tHtml.includes('<script>'), false);
    assert.ok(tHtml.includes('No saved run for Mira &lt;script&gt;x&lt;/script&gt; x Tomas yet. Press Start negotiation.'));
    assert.equal(rHtml.includes('<script>'), false);
    assert.ok(rHtml.includes('No saved run for Mira &lt;script&gt;x&lt;/script&gt; x Tomas yet. Press Start negotiation.'));
  });
});

describe('point 10: differentiator strip, prompt injection flags, and sanitised sentences stat', () => {
  it('includes all four differentiator points in index.html', () => {
    const html = readWebFile('index.html');
    assert.ok(html.includes('Evidence-linked card with honest gaps'));
    assert.ok(html.includes('A joint project with reasons, not just an introduction'));
    assert.ok(html.includes('Tiered disclosure over open MCP and A2A'));
    assert.ok(html.includes('A card built from your own assistant with a memory-export prompt'));
  });

  it('extracts and renders event data.flags with escaped match text and renders sanitized_sentences stat', () => {
    const flags = extractEventFlags(runRound2Fixture.transcript[0]);
    assert.equal(flags.length, 2);
    assert.equal(flags[0].kind, 'ignore_previous');
    assert.equal(flags[1].kind, 'score_demand');

    const grouped = groupEventsByRound(runRound2Fixture.transcript, 'nora', 'felix');
    const transcriptHtml = renderTranscript(grouped);
    assert.ok(transcriptHtml.includes('Possible prompt injection detected'));
    assert.ok(transcriptHtml.includes('ignore_previous'));
    assert.ok(transcriptHtml.includes('score_demand'));
    assert.equal(transcriptHtml.includes('<script>'), false);
    assert.ok(transcriptHtml.includes('&lt;script&gt;x&lt;/script&gt;'));

    const norm = normalizeResult(runRound2Fixture.result, {
      meta: runRound2Fixture.meta,
      transcript: runRound2Fixture.transcript,
    });
    assert.equal(norm.stats.sanitizedSentences, 2);
    const resultHtml = renderResult(norm);
    assert.ok(resultHtml.includes('Sanitised sentences'));
  });
});

describe('point 5 & point 7: total null-safety and locally computed public view label', () => {
  it('handles null, undefined, and { parties: null } across all renderers without throwing', () => {
    assert.doesNotThrow(() => renderConsentPanel({ parties: null }));
    assert.doesNotThrow(() => renderConsentPanel(null));
    assert.doesNotThrow(() => renderConsentPanel(undefined));
    assert.doesNotThrow(() => renderConsentPanel({ consent: null, parties: { a: null, b: null }, disclosuresA: null, disclosuresB: null, reveal: null }));
    assert.doesNotThrow(() => renderCardPanel(null));
    assert.doesNotThrow(() => renderCardPanel({ side: null, ownerCard: null, publicView: null }));
    assert.doesNotThrow(() => renderServiceAgentCard(null, null));
    assert.doesNotThrow(() => renderTranscript(null, null));
    assert.doesNotThrow(() => renderTranscript([null, { round: null, events: null }], { parties: null }));
    assert.doesNotThrow(() => renderResult(null, null));
    assert.doesNotThrow(() => renderResult({ kind: 'match', match: null, parties: null, stats: null, backend: null, projectIdeas: null }));
    assert.doesNotThrow(() => renderResult({ kind: 'service', match: null, parties: null, service: {} }));
    assert.doesNotThrow(() => renderRoomShortlist(null, null));
    assert.doesNotThrow(() => renderRefChip(null, null));
    assert.doesNotThrow(() => renderEvidenceCountsHtml(null));
  });

  it('labels public view as "computed locally" only when publicViewComputedLocally is true', () => {
    const localHtml = renderCardPanel({
      side: 'a',
      viewMode: 'public',
      ownerCard: noraCard,
      publicView: noraPublic,
      publicViewComputedLocally: true,
    });
    assert.ok(localHtml.includes('computed locally'));

    const serverHtml = renderCardPanel({
      side: 'a',
      viewMode: 'public',
      ownerCard: noraCard,
      publicView: noraPublic,
      publicViewComputedLocally: false,
    });
    assert.equal(serverHtml.includes('computed locally'), false);
  });
});

describe('point 6: async robustness, stale-response guard, poll deadline, retry & optional 404s', () => {
  it('drops stale async responses using createRequestTracker', () => {
    const tracker = createRequestTracker();
    const t1 = tracker.next('run');
    assert.equal(tracker.isCurrent('run', t1), true);
    const t2 = tracker.next('run');
    assert.equal(tracker.isCurrent('run', t1), false);
    assert.equal(tracker.isCurrent('run', t2), true);
    tracker.invalidate('run');
    assert.equal(tracker.isCurrent('run', t2), false);
  });

  it('expires polling cleanly after maxPolls or maxMs via createPollDeadline', () => {
    let clock = 1000;
    const dl = createPollDeadline({ maxMs: 5000, maxPolls: 3, now: () => clock });
    assert.equal(dl.step().expired, false);
    clock += 1000;
    assert.equal(dl.step().expired, false);
    clock += 4500;
    const res = dl.step();
    assert.equal(res.expired, true);
    assert.ok(res.reason.includes('timed out'));
  });

  it('retries a failed live GET once and stays in live mode if the retry succeeds', async () => {
    let calls = 0;
    const fakeFetch = async (url) => {
      calls += 1;
      if (calls === 1) {
        throw new Error('transient network blip');
      }
      return { ok: true, status: 200, json: async () => [{ id: 'mira' }] };
    };

    const client = createApiClient({ staticMode: false, fetchImpl: fakeFetch });
    const personas = await client.getPersonas();
    assert.equal(calls, 2);
    assert.equal(personas.length, 1);
    assert.equal(client.isStatic(), false);
  });

  it('does NOT switch to static mode on 404 for optional settings or room endpoints', async () => {
    assert.equal(resolveApiPath('settings', {}, { staticMode: false }), '/api/settings');
    assert.equal(resolveApiPath('settings', {}, { staticMode: true }), 'sample/api/settings.json');
    assert.equal(resolveApiPath('room', { id: 'mira', top: 3 }, { staticMode: false }), '/api/room/mira?top=3');
    assert.equal(resolveApiPath('room', { id: 'mira', top: 3 }, { staticMode: true }), 'sample/api/room/mira.json');

    let switched = false;
    const fakeFetch = async () => ({ ok: false, status: 404, json: async () => ({}) });
    const client = createApiClient({
      staticMode: false,
      fetchImpl: fakeFetch,
      onModeChange: () => {
        switched = true;
      },
    });

    const settings = await client.getSettings();
    const room = await client.getRoom('mira', 3);
    assert.equal(settings, null);
    assert.equal(room, null);
    assert.equal(client.isStatic(), false);
    assert.equal(switched, false);
  });
});

describe('point 4 & point 11: CSS class coverage, all exported sample runs, and zero remote URLs', () => {
  it('renders every exported run in web/sample/api/runs/ through the pure pipeline without throwing', { skip: skipUnlessSavedRuns() }, () => {
    const runsIndex = JSON.parse(readWebFile('sample/api/runs.json'));
    assert.ok(Array.isArray(runsIndex) && runsIndex.length > 0);

    for (const entry of runsIndex) {
      const runData = JSON.parse(readWebFile(`sample/api/runs/${entry.run_id}.json`));
      const transcript = Array.isArray(runData.transcript) ? runData.transcript : [];
      const norm = normalizeResult(runData.result, { meta: runData.meta, transcript });
      const grouped = groupEventsByRound(transcript, norm.parties.a.id, norm.parties.b.id);
      const tHtml = renderTranscript(grouped, { parties: norm.parties, totalEvents: transcript.length, visibleCount: transcript.length });
      const rHtml = renderResult(norm);
      const cHtml = renderConsentPanel({ consent: norm.consent, parties: norm.parties });

      assert.ok(tHtml.length > 0, `Transcript HTML empty for ${entry.run_id}`);
      assert.ok(rHtml.length > 0, `Result HTML empty for ${entry.run_id}`);
      assert.ok(cHtml.length > 0, `Consent HTML empty for ${entry.run_id}`);
    }
  });

  it('has a CSS rule in style.css for every class emitted by the renderers across all states and exported runs', { skip: skipUnlessSavedRuns() }, () => {
    const css = readWebFile('style.css');
    const htmlChunks = [];

    // Cards: owner, public (local), service, empty
    htmlChunks.push(renderCardPanel({ side: 'a', viewMode: 'owner', ownerCard: noraCard, publicView: noraPublic, highlightedItemId: 'it_24ee6507' }));
    htmlChunks.push(renderCardPanel({ side: 'a', viewMode: 'public', ownerCard: noraCard, publicView: noraPublic, publicViewComputedLocally: true }));
    htmlChunks.push(renderCardPanel({ side: 'b', viewMode: 'owner', ownerCard: null, publicView: null, serviceAgentCard: { name: 'GEO', skills: [{ id: 's1', name: 'S1', description: 'D', tags: ['geo'], examples: ['ex'] }] } }));
    htmlChunks.push(renderCardPanel({ side: 'b', viewMode: 'owner', ownerCard: null, publicView: null }));

    // Room shortlist
    htmlChunks.push(renderRoomShortlist(normalizeRoomShortlist(roomMiraFixture), { selectedPartyBId: 'jonas' }));

    // Round 2 fixture (flags, clamped text, 14 refs, basis, asked_only_topics, sanitized_sentences)
    const r2Norm = normalizeResult(runRound2Fixture.result, { meta: runRound2Fixture.meta, transcript: runRound2Fixture.transcript });
    htmlChunks.push(renderTranscript(groupEventsByRound(runRound2Fixture.transcript, 'nora', 'felix'), { parties: r2Norm.parties }));
    htmlChunks.push(renderResult(r2Norm));

    // Error & empty result/transcript states
    htmlChunks.push(renderTranscript([], { totalEvents: 0, visibleCount: 0 }));
    htmlChunks.push(renderResult(normalizeResult(null, { transcript: [] })));
    htmlChunks.push(renderResult(normalizeResult(null, { transcript: [{ seq: 0, round: 0, type: 'error', from: 'system', text: 'boom' }] })));

    // Consent states: awaiting, confirmed + reveal, closed, pending & decided disclosures
    htmlChunks.push(renderConsentPanel({
      consent: { a: { status: 'confirmed', at: '2026-12-12T10:00:00Z' }, b: { status: 'pending', at: null }, state: 'awaiting' },
      parties: r2Norm.parties,
      disclosuresA: [{ request_id: 'req_1', requester_id: 'agent:felix', item_ids: ['it_1'], reason: 'why', status: 'pending', decided_at: null, decided_by: null }],
      disclosuresB: [{ request_id: 'req_2', requester_id: 'agent:nora', item_ids: ['it_2'], reason: 'why', status: 'approved', decided_at: '2026-12-12T10:00:00Z', decided_by: 'owner' }],
      simulated: true,
    }));
    htmlChunks.push(renderConsentPanel({
      consent: { a: { status: 'confirmed', at: '2026-12-12T10:00:00Z' }, b: { status: 'confirmed', at: '2026-12-12T10:01:00Z' }, state: 'confirmed' },
      parties: r2Norm.parties,
      reveal: { a: { display_name: 'Nora', contact: 'n@example.org', items: [{ id: 'it_1', title: 'T', summary: 'S' }] }, b: { display_name: 'Felix', contact: 'f@example.org', items: [] } },
      simulated: true,
    }));
    htmlChunks.push(renderConsentPanel({
      consent: { a: { status: 'declined', at: '2026-12-12T10:00:00Z' }, b: { status: 'pending', at: null }, state: 'closed' },
      parties: r2Norm.parties,
    }));

    // All exported runs in web/sample/api/runs/
    const runsIndex = JSON.parse(readWebFile('sample/api/runs.json'));
    for (const entry of runsIndex) {
      const runData = JSON.parse(readWebFile(`sample/api/runs/${entry.run_id}.json`));
      const transcript = Array.isArray(runData.transcript) ? runData.transcript : [];
      const norm = normalizeResult(runData.result, { meta: runData.meta, transcript });
      const grouped = groupEventsByRound(transcript, norm.parties.a.id, norm.parties.b.id);
      htmlChunks.push(renderTranscript(grouped, { parties: norm.parties, totalEvents: transcript.length, visibleCount: transcript.length }));
      htmlChunks.push(renderResult(norm));
      htmlChunks.push(renderConsentPanel({ consent: norm.consent, parties: norm.parties }));
    }

    const combined = htmlChunks.join('\n');
    assert.ok(extractEmittedClasses(combined).size > 50);
    assert.ok(extractCssClasses(css).size > 50);

    const missing = findUnstyledClasses(combined, css);
    assert.deepEqual(missing, [], `Unstyled emitted classes: ${missing.join(', ')}`);
  });

  it('contains no remote scheme strings in page, stylesheet, or runtime scripts', () => {
    const files = [
      'index.html',
      'style.css',
      'app.js',
      'lib/api.js',
      'lib/async.js',
      'lib/cards.js',
      'lib/consent.js',
      'lib/css_audit.js',
      'lib/escape.js',
      'lib/pair.js',
      'lib/render.js',
      'lib/result.js',
      'lib/room.js',
      'lib/settings.js',
      'lib/transcript.js',
    ];
    const schemeRe = new RegExp('ht' + 'tps?://', 'i');
    for (const file of files) {
      const content = readWebFile(file);
      assert.equal(schemeRe.test(content), false, `Unexpected remote URL scheme in web/${file}`);
    }
  });
});
