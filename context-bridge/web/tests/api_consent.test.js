import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import { createApiClient, isStaticQuery, resolveApiPath } from '../lib/api.js';
import {
  applyDisclosureDecision,
  applyPartyConsent,
  buildSimulatedReveal,
  canReveal,
  deriveConsentState,
  getPendingDisclosureRequests,
  normalizeConsent,
} from '../lib/consent.js';

function loadJson(relativeToFixtures) {
  const url = new URL(`../../fixtures/${relativeToFixtures}`, import.meta.url);
  return JSON.parse(readFileSync(url, 'utf8'));
}

const noraCard = loadJson('mini_cards/nora.json');
const felixCard = loadJson('mini_cards/felix.json');

describe('api: path mapping in live and static modes', () => {
  it('maps all normative live endpoints', () => {
    assert.equal(resolveApiPath('personas', {}, { staticMode: false }), '/api/personas');
    assert.equal(
      resolveApiPath('card', { id: 'nora', view: 'owner' }, { staticMode: false }),
      '/api/cards/nora?view=owner',
    );
    assert.equal(
      resolveApiPath('card', { id: 'nora', view: 'public' }, { staticMode: false }),
      '/api/cards/nora?view=public',
    );
    assert.equal(
      resolveApiPath('card', { id: 'nora', view: 'for:agent:felix' }, { staticMode: false }),
      '/api/cards/nora?view=for%3Aagent%3Afelix',
    );
    assert.equal(resolveApiPath('runs', {}, { staticMode: false }), '/api/runs');
    assert.equal(
      resolveApiPath('run', { runId: 'sample-teammate-0001' }, { staticMode: false }),
      '/api/runs/sample-teammate-0001',
    );
    assert.equal(resolveApiPath('negotiate', {}, { staticMode: false }), '/api/negotiate');
    assert.equal(
      resolveApiPath('events', { runId: 'run-1', after: 4 }, { staticMode: false }),
      '/api/runs/run-1/events?after=4',
    );
    assert.equal(
      resolveApiPath('consentList', { ownerId: 'nora' }, { staticMode: false }),
      '/api/consent/nora',
    );
    assert.equal(
      resolveApiPath('consentDecide', { ownerId: 'nora', requestId: 'req_123' }, { staticMode: false }),
      '/api/consent/nora/req_123',
    );
    assert.equal(
      resolveApiPath('runConsent', { runId: 'run-1' }, { staticMode: false }),
      '/api/runs/run-1/consent',
    );
  });

  it('maps all normative static mode paths per DESIGN section 10', () => {
    assert.equal(resolveApiPath('personas', {}, { staticMode: true }), 'sample/api/personas.json');
    assert.equal(
      resolveApiPath('card', { id: 'nora', view: 'owner' }, { staticMode: true }),
      'sample/api/cards/nora.owner.json',
    );
    assert.equal(
      resolveApiPath('card', { id: 'nora', view: 'public' }, { staticMode: true }),
      'sample/api/cards/nora.public.json',
    );
    assert.equal(resolveApiPath('runs', {}, { staticMode: true }), 'sample/api/runs.json');
    assert.equal(
      resolveApiPath('run', { runId: 'sample-teammate-0001' }, { staticMode: true }),
      'sample/api/runs/sample-teammate-0001.json',
    );
    assert.equal(
      resolveApiPath('consentList', { ownerId: 'felix' }, { staticMode: true }),
      'sample/api/consent/felix.json',
    );
  });

  it('detects ?static=1 query parameter accurately', () => {
    assert.equal(isStaticQuery('?static=1'), true);
    assert.equal(isStaticQuery('?foo=bar&static=1'), true);
    assert.equal(isStaticQuery('?static=true'), true);
    assert.equal(isStaticQuery('?static=0'), false);
    assert.equal(isStaticQuery(''), false);
  });

  it('falls back to static mode automatically when live API is unreachable', async () => {
    const requestedUrls = [];
    let switched = false;

    const fakeFetch = async (url) => {
      requestedUrls.push(url);
      if (url.startsWith('/api/')) {
        throw new Error('ECONNREFUSED');
      }
      if (url === 'sample/api/personas.json') {
        return {
          ok: true,
          status: 200,
          json: async () => [{ id: 'nora', kind: 'person', display_name: 'Nora', headline: 'Journalist' }],
        };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    };

    const client = createApiClient({
      staticMode: false,
      fetchImpl: fakeFetch,
      onModeChange: ({ staticMode }) => {
        switched = staticMode;
      },
    });

    const personas = await client.getPersonas();
    assert.equal(personas.length, 1);
    assert.equal(personas[0].id, 'nora');
    assert.equal(client.isStatic(), true);
    assert.equal(switched, true);
    assert.deepEqual(requestedUrls, ['/api/personas', '/api/personas', 'sample/api/personas.json']);
    assert.ok(client.getFallbackReason().includes('/api/personas'));
  });

  it('simulates POST actions in static mode and labels them simulated', async () => {
    const fakeFetch = async (url) => {
      if (url === 'sample/api/runs.json') {
        return {
          ok: true,
          status: 200,
          json: async () => [
            { run_id: 'sample-teammate-0001', scenario: 'teammate_match', parties: { a: 'nora', b: 'felix' } },
          ],
        };
      }
      if (url === 'sample/api/runs/sample-teammate-0001.json') {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            meta: { run_id: 'sample-teammate-0001' },
            result: { consent: { a: { status: 'confirmed', at: null }, b: { status: 'pending', at: null }, state: 'awaiting' } },
            transcript: [
              { seq: 0, text: 'e0' },
              { seq: 1, text: 'e1' },
              { seq: 2, text: 'e2' },
            ],
          }),
        };
      }
      if (url === 'sample/api/consent/felix.json') {
        return {
          ok: true,
          status: 200,
          json: async () => [
            {
              request_id: 'req_1111',
              ts: '2026-12-12T19:40:12Z',
              owner_id: 'felix',
              requester_id: 'agent:nora',
              item_ids: ['it_feb47068'],
              reason: 'Sensor feed',
              status: 'pending',
              decided_at: null,
              decided_by: null,
            },
          ],
        };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    };

    const client = createApiClient({ staticMode: true, fetchImpl: fakeFetch });
    const start = await client.startNegotiation({ a: 'nora', b: 'felix', scenario: 'teammate_match', backend: 'mock', rounds: 3 });
    assert.equal(start.run_id, 'sample-teammate-0001');
    assert.equal(start.simulated, true);

    const poll1 = await client.pollRunEvents(start.run_id, -1);
    assert.equal(poll1.simulated, true);
    assert.equal(poll1.events.length, 2);
    assert.equal(poll1.done, false);

    const poll2 = await client.pollRunEvents(start.run_id, 1);
    assert.equal(poll2.events.length, 1);
    assert.equal(poll2.done, true);

    const consentRes = await client.submitRunConsent(start.run_id, 'b', 'confirmed', {
      cardA: noraCard,
      cardB: felixCard,
    });
    assert.equal(consentRes.simulated, true);
    assert.equal(consentRes.consent.state, 'confirmed');
    assert.ok(consentRes.reveal);
    assert.equal(consentRes.reveal.a.contact, 'nora.vale@example.org');
    assert.equal(consentRes.reveal.b.contact, 'felix.b@example.org');

    const discRes = await client.decideDisclosure('felix', 'req_1111', 'approved');
    assert.equal(discRes.simulated, true);
    assert.equal(discRes.status, 'approved');
  });
});

describe('consent: match consent and disclosure queue state logic', () => {
  it('derives awaiting, confirmed, and closed states accurately', () => {
    assert.equal(deriveConsentState('pending', 'pending'), 'awaiting');
    assert.equal(deriveConsentState('confirmed', 'pending'), 'awaiting');
    assert.equal(deriveConsentState('confirmed', 'confirmed'), 'confirmed');
    assert.equal(deriveConsentState('confirmed', 'declined'), 'closed');
    assert.equal(deriveConsentState('declined', 'pending'), 'closed');
  });

  it('allows reveal only after both parties confirm', () => {
    let c = normalizeConsent(null);
    assert.equal(canReveal(c), false);

    c = applyPartyConsent(c, 'a', 'confirmed', '2026-12-12T20:00:00Z');
    assert.equal(c.state, 'awaiting');
    assert.equal(canReveal(c), false);

    const declined = applyPartyConsent(c, 'b', 'declined', '2026-12-12T20:01:00Z');
    assert.equal(declined.state, 'closed');
    assert.equal(canReveal(declined), false);

    const confirmed = applyPartyConsent(c, 'b', 'confirmed', '2026-12-12T20:02:00Z');
    assert.equal(confirmed.state, 'confirmed');
    assert.equal(canReveal(confirmed), true);
  });

  it('builds simulated reveal with contacts and never includes private card items', () => {
    const reveal = buildSimulatedReveal(noraCard, felixCard);
    assert.equal(reveal.a.contact, 'nora.vale@example.org');
    assert.equal(reveal.b.contact, 'felix.b@example.org');

    const serialized = JSON.stringify(reveal);
    assert.equal(serialized.includes('CANARY-PRIV-nora-7f3a2c91'), false);
    assert.equal(serialized.includes('CANARY-PRIV-nora-c4e81b06'), false);
    assert.equal(serialized.includes('CANARY-PRIV-felix-2b6d9e70'), false);
    assert.equal(serialized.includes('CANARY-PRIV-felix-e0f4471c'), false);
  });

  it('filters pending disclosure requests and applies owner approve/deny decisions', () => {
    const queue = [
      {
        request_id: 'req_a1b2c3d4e5f6',
        ts: '2026-12-12T19:40:12Z',
        owner_id: 'felix',
        requester_id: 'agent:nora',
        item_ids: ['it_feb47068'],
        reason: 'Live sensor data could feed a data story',
        status: 'pending',
        decided_at: null,
        decided_by: null,
      },
      {
        request_id: 'req_0f9e8d7c6b5a',
        ts: '2026-12-12T20:05:14Z',
        owner_id: 'felix',
        requester_id: 'agent:nora',
        item_ids: ['it_20ceaa92'],
        reason: 'Old request',
        status: 'expired',
        decided_at: '2026-12-12T20:05:15Z',
        decided_by: 'timeout',
      },
    ];

    assert.equal(getPendingDisclosureRequests(queue).length, 1);

    const { requests, updated } = applyDisclosureDecision(
      queue,
      'req_a1b2c3d4e5f6',
      'denied',
      '2026-12-12T20:10:00Z',
    );
    assert.equal(updated.status, 'denied');
    assert.equal(updated.decided_by, 'owner');
    assert.equal(getPendingDisclosureRequests(requests).length, 0);
  });
});
