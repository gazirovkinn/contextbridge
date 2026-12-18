import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { normalizeResult } from '../lib/result.js';
import { parseTranscriptJsonl } from '../lib/transcript.js';

function loadJson(relativeToFixtures) {
  const url = new URL(`../../fixtures/${relativeToFixtures}`, import.meta.url);
  return JSON.parse(readFileSync(url, 'utf8'));
}

function loadText(relativeToFixtures) {
  const url = new URL(`../../fixtures/${relativeToFixtures}`, import.meta.url);
  return readFileSync(url, 'utf8');
}

const teammateResult = loadJson('sample_run/teammate/result.json');
const teammateMeta = loadJson('sample_run/teammate/meta.json');
const teammateTranscript = parseTranscriptJsonl(loadText('sample_run/teammate/transcript.jsonl'));

const serviceResult = loadJson('sample_run/service/result.json');
const serviceMeta = loadJson('sample_run/service/meta.json');
const serviceTranscript = parseTranscriptJsonl(loadText('sample_run/service/transcript.jsonl'));

describe('result: normalizing teammate match, no_match, service, and edge cases', () => {
  it('normalizes the teammate match sample run', () => {
    const norm = normalizeResult(teammateResult, { meta: teammateMeta, transcript: teammateTranscript });
    assert.equal(norm.kind, 'match');
    assert.equal(norm.runId, 'sample-teammate-0001');
    assert.equal(norm.parties.a.id, 'nora');
    assert.equal(norm.parties.b.id, 'felix');
    assert.equal(norm.match.score, 64);
    assert.equal(norm.match.verdict, 'possible');
    assert.equal(norm.match.scoreParts.overlap, 0.18);
    assert.equal(norm.match.scoreParts.complementarity, 0.95);
    assert.equal(norm.match.reasons.length, 2);
    assert.equal(norm.match.complementaryGaps.length, 2);
    assert.equal(norm.match.notConfirmed.length, 2);
    assert.equal(norm.projectIdeas.length, 3);
    assert.equal(norm.projectIdeas[0].title, 'Ask the rent tracker');
    assert.equal(norm.projectIdeas[0].usesUnconfirmed, false);
    assert.equal(norm.projectIdeas[1].usesUnconfirmed, true);
    assert.equal(norm.projectIdeas[2].usesUnconfirmed, true);
    assert.equal(norm.stats.modelCalls, 8);
    assert.equal(norm.stats.guardViolations, 0);
    assert.equal(norm.consent.state, 'awaiting');
    assert.equal(norm.consent.a.status, 'confirmed');
    assert.equal(norm.consent.b.status, 'pending');
  });

  it('normalizes a no_match verdict with zero project ideas', () => {
    const rawNoMatch = {
      schema_version: 'cb.result/0.1',
      run_id: 'run-nomatch-1',
      scenario: 'teammate_match',
      created_at: '2026-12-12T20:10:00Z',
      parties: [
        { id: 'mira', role: 'a', kind: 'person', display_name: 'Mira' },
        { id: 'tomas', role: 'b', kind: 'person', display_name: 'Tomas' },
      ],
      backend: { engine: 'mock', model: 'mock-1' },
      match: {
        score: 14,
        verdict: 'no_match',
        score_parts: { overlap: 0.05, complementarity: 0.2, model_adjustment: 0 },
        reasons: [{ text: 'No shared domain or complementary needs.', evidence: { a: [], b: [] } }],
        overlap_topics: [],
        complementary_gaps: [],
        not_confirmed: [],
      },
      project_ideas: [],
      service: null,
      consent: { a: { status: 'pending', at: null }, b: { status: 'pending', at: null }, state: 'awaiting' },
      stats: { rounds: 1, model_calls: 4, seconds: 0.03, tokens_in: null, tokens_out: null, disclosure_requests: 0, guard_violations: 0 },
    };

    const norm = normalizeResult(rawNoMatch);
    assert.equal(norm.kind, 'no_match');
    assert.equal(norm.match.verdict, 'no_match');
    assert.equal(norm.match.verdictLabel, 'No match');
    assert.equal(norm.projectIdeas.length, 0);
    assert.equal(norm.match.reasons.length, 1);
  });

  it('normalizes the service request sample run preserving caveats verbatim', () => {
    const norm = normalizeResult(serviceResult, { meta: serviceMeta, transcript: serviceTranscript });
    assert.equal(norm.kind, 'service');
    assert.equal(norm.parties.a.id, 'aiclub');
    assert.equal(norm.parties.b.id, 'geo-lab');
    assert.equal(norm.parties.b.kind, 'service');
    assert.equal(norm.match.score, 78);
    assert.equal(norm.match.verdict, 'strong');
    assert.equal(norm.projectIdeas.length, 0);

    assert.ok(norm.service);
    assert.equal(norm.service.serviceId, 'geo-lab');
    assert.equal(norm.service.request.depth, 'quick');
    assert.equal(norm.service.report.scores.mentionRate, 0.42);
    assert.deepEqual(norm.service.report.scores.ci95.mentionRate, [0.3, 0.55]);
    assert.deepEqual(norm.service.report.scores.ci95.top3Rate, [0.16, 0.37]);
    assert.equal(norm.service.report.competitors.length, 2);
    assert.equal(norm.service.report.topGaps.length, 2);
    assert.equal(norm.service.recommendations.length, 3);
    assert.equal(norm.service.recommendations[0].fit.score, 0.9);
    assert.equal(norm.service.recommendations[2].fit.score, 0.95);
    assert.deepEqual(norm.service.caveats, ['demo data, not a measurement']);
  });

  it('recovers result from transcript result event when rawResult is null', () => {
    const norm = normalizeResult(null, { meta: teammateMeta, transcript: teammateTranscript });
    assert.equal(norm.kind, 'match');
    assert.equal(norm.match.score, 64);
    assert.equal(norm.projectIdeas.length, 3);
  });

  it('handles failed run with error event and missing optional fields cleanly', () => {
    const errTranscript = [
      { seq: 0, round: 0, phase: 'setup', from: 'system', to: 'all', type: 'error', text: 'Backend timeout', data: {}, refs: [], call: null },
    ];
    const norm = normalizeResult(null, { meta: { run_id: 'run-err', status: 'failed' }, transcript: errTranscript });
    assert.equal(norm.kind, 'error');
    assert.equal(norm.errors.length, 1);
    assert.equal(norm.errors[0].text, 'Backend timeout');

    const emptyNorm = normalizeResult(null, { transcript: [] });
    assert.equal(emptyNorm.kind, 'empty');
  });
});
