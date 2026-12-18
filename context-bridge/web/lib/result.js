/**
 * Pure normalization for ContextBridge run results across all three result shapes:
 *   1. 'match'    (teammate_match with verdict strong | possible)
 *   2. 'no_match' (teammate_match with verdict no_match; 0 project ideas)
 *   3. 'service'  (service_request with GEO report, recommendations, verbatim caveats)
 * Plus safe handling for 'error' and 'empty' runs with missing optional fields.
 */

import { normalizeConsent } from './consent.js';

const VERDICT_LABELS = {
  strong: 'Strong match',
  possible: 'Possible match',
  no_match: 'No match',
};

/**
 * Extract normalized party A and party B objects from result.parties (array)
 * and/or meta.parties (object {a, b}).
 *
 * @param {object|null|undefined} rawResult
 * @param {object|null|undefined} meta
 */
export function extractParties(rawResult, meta = null) {
  let partyA = null;
  let partyB = null;

  if (Array.isArray(rawResult?.parties)) {
    for (const p of rawResult.parties) {
      if (!p || typeof p !== 'object') continue;
      if (p.role === 'a') {
        partyA = {
          id: p.id || 'a',
          role: 'a',
          kind: p.kind || 'person',
          display_name: p.display_name || p.id || 'Party A',
        };
      } else if (p.role === 'b') {
        partyB = {
          id: p.id || 'b',
          role: 'b',
          kind: p.kind || 'person',
          display_name: p.display_name || p.id || 'Party B',
        };
      }
    }
  }

  const metaParties = meta?.parties;
  if (!partyA && metaParties) {
    const idA = Array.isArray(metaParties) ? metaParties[0]?.id : metaParties.a;
    if (typeof idA === 'string' && idA) {
      partyA = { id: idA, role: 'a', kind: 'person', display_name: idA };
    }
  }
  if (!partyB && metaParties) {
    const idB = Array.isArray(metaParties) ? metaParties[1]?.id : metaParties.b;
    if (typeof idB === 'string' && idB) {
      partyB = { id: idB, role: 'b', kind: 'person', display_name: idB };
    }
  }

  return {
    a: partyA || { id: 'a', role: 'a', kind: 'person', display_name: 'Party A' },
    b: partyB || { id: 'b', role: 'b', kind: 'person', display_name: 'Party B' },
  };
}

function normalizePairEvidence(ev) {
  return {
    a: Array.isArray(ev?.a) ? ev.a.filter((x) => typeof x === 'string') : [],
    b: Array.isArray(ev?.b) ? ev.b.filter((x) => typeof x === 'string') : [],
  };
}

function normalizeBasisCounts(rawBasis) {
  if (!rawBasis || typeof rawBasis !== 'object') {
    return null;
  }
  const built = typeof rawBasis.built === 'number' && Number.isFinite(rawBasis.built) ? rawBasis.built : 0;
  const wrote = typeof rawBasis.wrote === 'number' && Number.isFinite(rawBasis.wrote) ? rawBasis.wrote : 0;
  const asked = typeof rawBasis.asked === 'number' && Number.isFinite(rawBasis.asked) ? rawBasis.asked : 0;
  const hasAnyField =
    typeof rawBasis.built === 'number' ||
    typeof rawBasis.wrote === 'number' ||
    typeof rawBasis.asked === 'number';
  if (!hasAnyField) {
    return null;
  }
  return { built, wrote, asked };
}

function normalizeAskedOnlyTopics(rawAsked) {
  if (!rawAsked || typeof rawAsked !== 'object') {
    return { a: [], b: [] };
  }
  return {
    a: Array.isArray(rawAsked.a) ? rawAsked.a.filter((t) => typeof t === 'string' && t.trim()) : [],
    b: Array.isArray(rawAsked.b) ? rawAsked.b.filter((t) => typeof t === 'string' && t.trim()) : [],
  };
}

function normalizeMatch(rawMatch) {
  const m = rawMatch && typeof rawMatch === 'object' ? rawMatch : {};
  const verdict = typeof m.verdict === 'string' && VERDICT_LABELS[m.verdict] ? m.verdict : 'unknown';
  const sp = m.score_parts && typeof m.score_parts === 'object' ? m.score_parts : {};

  return {
    score: typeof m.score === 'number' && Number.isFinite(m.score) ? m.score : null,
    verdict,
    verdictLabel: VERDICT_LABELS[verdict] || 'Result',
    scoreParts: {
      overlap: typeof sp.overlap === 'number' ? sp.overlap : null,
      complementarity: typeof sp.complementarity === 'number' ? sp.complementarity : null,
      modelAdjustment: typeof sp.model_adjustment === 'number' ? sp.model_adjustment : 0,
      modelAdjustmentReason:
        typeof sp.model_adjustment_reason === 'string' && sp.model_adjustment_reason.trim()
          ? sp.model_adjustment_reason
          : null,
    },
    reasons: Array.isArray(m.reasons)
      ? m.reasons
          .filter((r) => r && typeof r === 'object')
          .map((r) => ({
            text: typeof r.text === 'string' ? r.text : '',
            evidence: normalizePairEvidence(r.evidence),
            basis: normalizeBasisCounts(r.basis),
          }))
      : [],
    overlapTopics: Array.isArray(m.overlap_topics)
      ? m.overlap_topics.filter((t) => typeof t === 'string')
      : [],
    askedOnlyTopics: normalizeAskedOnlyTopics(m.asked_only_topics),
    complementaryGaps: Array.isArray(m.complementary_gaps)
      ? m.complementary_gaps
          .filter((g) => g && typeof g === 'object')
          .map((g) => ({
            need: typeof g.need === 'string' ? g.need : '',
            neededBy: g.needed_by === 'b' ? 'b' : 'a',
            coveredBy: g.covered_by === 'a' ? 'a' : 'b',
            evidence: normalizePairEvidence(g.evidence),
            basis: normalizeBasisCounts(g.basis),
          }))
      : [],
    notConfirmed: Array.isArray(m.not_confirmed)
      ? m.not_confirmed.filter((x) => typeof x === 'string' && x.trim())
      : [],
  };
}

function normalizeProjectIdeas(rawIdeas) {
  if (!Array.isArray(rawIdeas)) {
    return [];
  }
  return rawIdeas
    .filter((idea) => idea && typeof idea === 'object')
    .map((idea) => ({
      title: typeof idea.title === 'string' ? idea.title : 'Untitled idea',
      pitch: typeof idea.pitch === 'string' ? idea.pitch : '',
      whyThisPair: typeof idea.why_this_pair === 'string' ? idea.why_this_pair : '',
      roles: {
        a: typeof idea.roles?.a === 'string' ? idea.roles.a : '',
        b: typeof idea.roles?.b === 'string' ? idea.roles.b : '',
      },
      firstStep: typeof idea.first_step === 'string' ? idea.first_step : '',
      evidence: normalizePairEvidence(idea.evidence),
      usesUnconfirmed: Boolean(idea.uses_unconfirmed),
    }));
}

function normalizeService(rawService) {
  if (!rawService || typeof rawService !== 'object') {
    return null;
  }

  const rawReport = rawService.report && typeof rawService.report === 'object' ? rawService.report : null;
  const rawScores = rawReport?.scores && typeof rawReport.scores === 'object' ? rawReport.scores : {};
  const rawCi = rawScores.ci95 && typeof rawScores.ci95 === 'object' ? rawScores.ci95 : {};

  // Collect caveats verbatim from both service.caveats and report.caveats, preserving order and exact wording.
  const caveatSeen = new Set();
  const caveats = [];
  const pushCaveat = (c) => {
    if (typeof c === 'string' && c.length > 0 && !caveatSeen.has(c)) {
      caveatSeen.add(c);
      caveats.push(c);
    }
  };
  if (Array.isArray(rawService.caveats)) {
    rawService.caveats.forEach(pushCaveat);
  }
  if (Array.isArray(rawReport?.caveats)) {
    rawReport.caveats.forEach(pushCaveat);
  }

  const parseCiPair = (pair) =>
    Array.isArray(pair) && pair.length >= 2 && typeof pair[0] === 'number' && typeof pair[1] === 'number'
      ? [pair[0], pair[1]]
      : null;

  const report = rawReport
    ? {
        jobId: typeof rawReport.job_id === 'string' ? rawReport.job_id : '',
        offer: rawReport.offer && typeof rawReport.offer === 'object' ? rawReport.offer : {},
        measuredAt: typeof rawReport.measured_at === 'string' ? rawReport.measured_at : null,
        engines: Array.isArray(rawReport.engines)
          ? rawReport.engines.filter((e) => typeof e === 'string')
          : [],
        sample: {
          intents: typeof rawReport.sample?.intents === 'number' ? rawReport.sample.intents : null,
          prompts: typeof rawReport.sample?.prompts === 'number' ? rawReport.sample.prompts : null,
          runs: typeof rawReport.sample?.runs === 'number' ? rawReport.sample.runs : null,
        },
        scores: {
          mentionRate: typeof rawScores.mention_rate === 'number' ? rawScores.mention_rate : null,
          top3Rate: typeof rawScores.top3_rate === 'number' ? rawScores.top3_rate : null,
          avgPosition: typeof rawScores.avg_position === 'number' ? rawScores.avg_position : null,
          shareOfVoice: typeof rawScores.share_of_voice === 'number' ? rawScores.share_of_voice : null,
          sentiment: typeof rawScores.sentiment === 'number' ? rawScores.sentiment : null,
          ci95: {
            mentionRate: parseCiPair(rawCi.mention_rate),
            top3Rate: parseCiPair(rawCi.top3_rate),
          },
        },
        competitors: Array.isArray(rawReport.competitors)
          ? rawReport.competitors
              .filter((c) => c && typeof c === 'object')
              .map((c) => ({
                name: typeof c.name === 'string' ? c.name : 'Competitor',
                mentionRate: typeof c.mention_rate === 'number' ? c.mention_rate : null,
                top3Rate: typeof c.top3_rate === 'number' ? c.top3_rate : null,
              }))
          : [],
        topGaps: Array.isArray(rawReport.top_gaps)
          ? rawReport.top_gaps
              .filter((g) => g && typeof g === 'object')
              .map((g) => ({
                criterion: typeof g.criterion === 'string' ? g.criterion : '',
                finding: typeof g.finding === 'string' ? g.finding : '',
                evidenceUrls: Array.isArray(g.evidence_urls)
                  ? g.evidence_urls.filter((u) => typeof u === 'string')
                  : [],
              }))
          : [],
        caveats: Array.isArray(rawReport.caveats)
          ? rawReport.caveats.filter((c) => typeof c === 'string')
          : [],
      }
    : null;

  const recommendations = Array.isArray(rawService.recommendations)
    ? rawService.recommendations
        .filter((rec) => rec && typeof rec === 'object')
        .map((rec) => ({
          id: typeof rec.id === 'string' ? rec.id : '',
          action: typeof rec.action === 'string' ? rec.action : '',
          why: typeof rec.why === 'string' ? rec.why : '',
          effort: typeof rec.effort === 'string' ? rec.effort : 'medium',
          expectedEffect: typeof rec.expected_effect === 'string' ? rec.expected_effect : '',
          remeasureAfterDays:
            typeof rec.remeasure_after_days === 'number' ? rec.remeasure_after_days : null,
          evidence: Array.isArray(rec.evidence)
            ? rec.evidence
                .filter((e) => e && typeof e === 'object')
                .map((e) => ({
                  source: typeof e.source === 'string' ? e.source : '',
                  url: typeof e.url === 'string' ? e.url : '',
                  result: typeof e.result === 'string' ? e.result : '',
                }))
            : [],
          fit: rec.fit && typeof rec.fit === 'object'
            ? {
                score: typeof rec.fit.score === 'number' ? rec.fit.score : null,
                why: typeof rec.fit.why === 'string' ? rec.fit.why : '',
                cardEvidence: Array.isArray(rec.fit.card_evidence)
                  ? rec.fit.card_evidence.filter((id) => typeof id === 'string')
                  : [],
              }
            : { score: null, why: '', cardEvidence: [] },
        }))
    : [];

  // Contract v1.1 (DESIGN 18.7): read from the report first, then from the service object. All optional.
  const pick = (key) => {
    if (rawReport && rawReport[key] !== undefined && rawReport[key] !== null) return rawReport[key];
    if (rawService[key] !== undefined && rawService[key] !== null) return rawService[key];
    return undefined;
  };
  const rawDataSource = pick('data_source');
  const rawOfferMatches = pick('offer_matches_request');
  const rawContextUsed = pick('context_used');
  const rawClaimChecks = pick('claim_checks');
  const v11 = {
    dataSource: typeof rawDataSource === 'string' && rawDataSource.trim() ? rawDataSource.trim() : null,
    offerMatchesRequest: typeof rawOfferMatches === 'boolean' ? rawOfferMatches : null,
    contextUsed:
      rawContextUsed && typeof rawContextUsed === 'object'
        ? {
            fields: Array.isArray(rawContextUsed.fields)
              ? rawContextUsed.fields.filter((f) => typeof f === 'string')
              : [],
            effect: typeof rawContextUsed.effect === 'string' ? rawContextUsed.effect : null,
          }
        : null,
    claimChecks: Array.isArray(rawClaimChecks)
      ? rawClaimChecks
          .filter((c) => c && typeof c === 'object')
          .map((c) => ({
            itemId: typeof c.item_id === 'string' ? c.item_id : '',
            claimText: typeof c.text === 'string' ? c.text : typeof c.claim === 'string' ? c.claim : '',
            verdict: typeof c.verdict === 'string' ? c.verdict : 'not_measured',
            mentions: typeof c.mentions === 'number' ? c.mentions : null,
            runs: typeof c.runs === 'number' ? c.runs : null,
          }))
      : [],
  };
  const hasV11 =
    v11.dataSource !== null || v11.offerMatchesRequest !== null || v11.contextUsed !== null || v11.claimChecks.length > 0;

  return {
    v11: hasV11 ? v11 : null,
    serviceId: typeof rawService.service_id === 'string' ? rawService.service_id : 'service',
    agentCard: rawService.agent_card && typeof rawService.agent_card === 'object' ? rawService.agent_card : null,
    request: rawService.request && typeof rawService.request === 'object' ? rawService.request : {},
    report,
    recommendations,
    caveats,
  };
}

function normalizeStats(rawStats, meta = null) {
  const s = rawStats && typeof rawStats === 'object' ? rawStats : {};
  const rawSanitized =
    typeof s.sanitized_sentences === 'number' && Number.isFinite(s.sanitized_sentences)
      ? s.sanitized_sentences
      : typeof s.sanitised_sentences === 'number' && Number.isFinite(s.sanitised_sentences)
        ? s.sanitised_sentences
        : null;
  return {
    rounds: typeof s.rounds === 'number' ? s.rounds : (typeof meta?.rounds === 'number' ? meta.rounds : 0),
    modelCalls: typeof s.model_calls === 'number' ? s.model_calls : (typeof meta?.model_calls === 'number' ? meta.model_calls : 0),
    seconds: typeof s.seconds === 'number' ? s.seconds : (typeof meta?.seconds === 'number' ? meta.seconds : null),
    tokensIn: typeof s.tokens_in === 'number' ? s.tokens_in : null,
    tokensOut: typeof s.tokens_out === 'number' ? s.tokens_out : null,
    disclosureRequests: typeof s.disclosure_requests === 'number' ? s.disclosure_requests : 0,
    guardViolations: typeof s.guard_violations === 'number' ? s.guard_violations : 0,
    sanitizedSentences: rawSanitized,
  };
}

/**
 * Normalize any run result (or partial/failed run) into a uniform model for rendering.
 *
 * @param {object|null|undefined} rawResult
 * @param {{ meta?: object|null, transcript?: Array<object> }} [context]
 */
export function normalizeResult(rawResult, context = {}) {
  const { meta = null, transcript = [] } = context;
  const safeTranscript = Array.isArray(transcript) ? transcript : [];

  const errors = safeTranscript
    .filter((ev) => ev && ev.type === 'error')
    .map((ev) => ({
      seq: typeof ev.seq === 'number' ? ev.seq : null,
      from: typeof ev.from === 'string' ? ev.from : 'system',
      text: typeof ev.text === 'string' ? ev.text : 'Run failed with an unknown error.',
      ts: typeof ev.ts === 'string' ? ev.ts : null,
    }));

  // Recover result from transcript if result.json was not fetched separately yet
  let effectiveResult = rawResult && typeof rawResult === 'object' ? rawResult : null;
  if (!effectiveResult) {
    for (let i = safeTranscript.length - 1; i >= 0; i -= 1) {
      const ev = safeTranscript[i];
      if (ev && ev.type === 'result' && ev.data && typeof ev.data.result === 'object' && ev.data.result) {
        effectiveResult = ev.data.result;
        break;
      }
    }
  }

  const parties = extractParties(effectiveResult, meta);

  if (!effectiveResult) {
    const kind = errors.length > 0 || meta?.status === 'failed' ? 'error' : 'empty';
    return {
      kind,
      runId: meta?.run_id || null,
      scenario: meta?.scenario || 'teammate_match',
      createdAt: meta?.created_at || null,
      parties,
      backend: {
        engine: meta?.backend?.engine || 'unknown',
        model: meta?.backend?.model || '',
      },
      match: normalizeMatch(null),
      projectIdeas: [],
      service: null,
      consent: normalizeConsent(null),
      stats: normalizeStats(null, meta),
      errors,
    };
  }

  const scenario = effectiveResult.scenario || meta?.scenario || 'teammate_match';
  const match = normalizeMatch(effectiveResult.match);
  const hasService = scenario === 'service_request' || (effectiveResult.service != null && typeof effectiveResult.service === 'object');

  let kind = 'match';
  if (hasService) {
    kind = 'service';
  } else if (match.verdict === 'no_match') {
    kind = 'no_match';
  }

  const projectIdeas = kind === 'match' ? normalizeProjectIdeas(effectiveResult.project_ideas) : [];
  const service = kind === 'service' ? normalizeService(effectiveResult.service) : null;

  return {
    kind,
    runId: effectiveResult.run_id || meta?.run_id || null,
    scenario,
    createdAt: effectiveResult.created_at || meta?.created_at || null,
    parties,
    backend: {
      engine: effectiveResult.backend?.engine || meta?.backend?.engine || 'unknown',
      model: effectiveResult.backend?.model || meta?.backend?.model || '',
    },
    match,
    projectIdeas,
    service,
    consent: normalizeConsent(effectiveResult.consent),
    stats: normalizeStats(effectiveResult.stats, meta),
    errors,
  };
}
