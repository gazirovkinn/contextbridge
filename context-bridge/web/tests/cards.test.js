import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  computePublicView,
  groupItemsBySection,
  resolveReference,
  summarizeVisibility,
} from '../lib/cards.js';

function loadJson(relativeToFixtures) {
  const url = new URL(`../../fixtures/${relativeToFixtures}`, import.meta.url);
  return JSON.parse(readFileSync(url, 'utf8'));
}

const noraCard = loadJson('mini_cards/nora.json');
const felixCard = loadJson('mini_cards/felix.json');

describe('cards: section grouping', () => {
  it('groups Nora owner card items into canonical section order', () => {
    const sections = groupItemsBySection(noraCard.items);
    const keys = sections.map((s) => s.key);
    assert.deepEqual(keys, ['skill', 'project', 'working_on', 'looking_for', 'can_give', 'note']);

    const skillSec = sections.find((s) => s.key === 'skill');
    assert.equal(skillSec.label, 'Skills');
    assert.equal(skillSec.items.length, 2);

    const noteSec = sections.find((s) => s.key === 'note');
    assert.equal(noteSec.label, 'Notes');
    assert.equal(noteSec.items.length, 2);
  });

  it('places teasers into their matching sections alongside public items', () => {
    const publicView = computePublicView(noraCard);
    const sections = groupItemsBySection(publicView.items, publicView.teasers);
    const workingOn = sections.find((s) => s.key === 'working_on');
    assert.ok(workingOn);
    assert.equal(workingOn.items.length, 0);
    assert.equal(workingOn.teasers.length, 1);
    assert.equal(workingOn.teasers[0].id, 'it_6f2a2306');

    // Private notes section should not appear in public view at all
    assert.equal(sections.find((s) => s.key === 'note'), undefined);
  });

  it('appends unknown sections safely without throwing', () => {
    const sections = groupItemsBySection([
      { id: 'it_11111111', section: 'custom_bucket', title: 'Custom' },
      { id: 'it_22222222', section: 'skill', title: 'Skill' },
    ]);
    assert.deepEqual(
      sections.map((s) => s.key),
      ['skill', 'custom_bucket'],
    );
    assert.equal(sections[1].label, 'Custom bucket');
  });
});

describe('cards: owner view vs public view', () => {
  it('computes Nora public view excluding private items, teaserless on_request items, and private contact', () => {
    const view = computePublicView(noraCard);
    assert.equal(view.schema_version, 'cb.view/0.1');
    assert.equal(view.audience, 'public');
    assert.equal(view.items.length, 4);
    assert.equal(view.teasers.length, 1);
    assert.equal(view.teasers[0].id, 'it_6f2a2306');
    assert.equal(
      view.teasers[0].teaser,
      'An ongoing energy-price investigation (details on request)',
    );

    // on_request contact must not leak into public view
    assert.equal('contact' in view.owner, false);

    // Stripped evidence has no raw locator or evidence id
    const d3Evidence = view.items[0].evidence[0];
    assert.equal('locator' in d3Evidence, false);
    assert.equal('id' in d3Evidence, false);
    assert.equal(d3Evidence.connector, 'github');

    // No private or ungranted on_request canary strings anywhere in serialized public view
    const serialized = JSON.stringify(view);
    assert.equal(serialized.includes('CANARY-PRIV-nora-7f3a2c91'), false);
    assert.equal(serialized.includes('CANARY-PRIV-nora-c4e81b06'), false);
    assert.equal(serialized.includes('CANARY-REQ-nora-5d1e9a42'), false);
    assert.equal(serialized.includes('CANARY-REQ-nora-0b7c33f1'), false);
    // Teaserless on_request item it_9fc88dfe is completely omitted
    assert.equal(serialized.includes('it_9fc88dfe'), false);
  });

  it('promotes a granted on_request item on Felix card from teaser into full items', () => {
    const baseView = computePublicView(felixCard);
    assert.equal(baseView.items.length, 4);
    assert.equal(baseView.teasers.length, 2);

    const grantedView = computePublicView(felixCard, ['it_feb47068'], 'agent:nora');
    assert.equal(grantedView.items.length, 5);
    assert.equal(grantedView.teasers.length, 1);
    assert.equal(grantedView.teasers[0].id, 'it_20ceaa92');
    assert.ok(grantedView.items.some((it) => it.id === 'it_feb47068' && it.title === 'Drone telemetry dashboard'));

    const serialized = JSON.stringify(grantedView);
    assert.equal(serialized.includes('CANARY-PRIV-felix-2b6d9e70'), false);
    assert.equal(serialized.includes('CANARY-PRIV-felix-e0f4471c'), false);
  });

  it('summarizes access breakdown between owner card and public view', () => {
    const publicView = computePublicView(noraCard);
    const summary = summarizeVisibility(noraCard, publicView);
    assert.equal(summary.totalOwnerItems, 8);
    assert.equal(summary.publicCount, 4);
    assert.equal(summary.onRequestCount, 2);
    assert.equal(summary.privateCount, 2);
    assert.equal(summary.visibleItemsCount, 4);
    assert.equal(summary.teaserCount, 1);
    assert.equal(summary.omittedOnRequestCount, 1);
    assert.equal(summary.withheldCount, 3);
  });
});

describe('cards: reference chip resolution', () => {
  const publicNora = computePublicView(noraCard);
  const publicFelix = computePublicView(felixCard);

  it('resolves public item in both owner and public views', () => {
    const res = resolveReference('it_25e227bb', {
      ownerCardA: noraCard,
      publicViewA: publicNora,
      modeA: 'public',
      ownerCardB: felixCard,
      publicViewB: publicFelix,
      modeB: 'public',
    });
    assert.equal(res.found, true);
    assert.equal(res.side, 'a');
    assert.equal(res.visibility, 'full');
    assert.equal(res.title, 'Vienna rent tracker');
  });

  it('resolves on_request item with teaser as full in owner view and teaser in public view', () => {
    const inOwner = resolveReference('it_feb47068', {
      ownerCardA: noraCard,
      publicViewA: publicNora,
      modeA: 'owner',
      ownerCardB: felixCard,
      publicViewB: publicFelix,
      modeB: 'owner',
    });
    assert.equal(inOwner.visibility, 'full');
    assert.equal(inOwner.side, 'b');
    assert.equal(inOwner.title, 'Drone telemetry dashboard');

    const inPublic = resolveReference('it_feb47068', {
      ownerCardA: noraCard,
      publicViewA: publicNora,
      modeA: 'public',
      ownerCardB: felixCard,
      publicViewB: publicFelix,
      modeB: 'public',
    });
    assert.equal(inPublic.visibility, 'teaser');
    assert.equal(inPublic.side, 'b');
    assert.equal(inPublic.title, 'A side project with live sensor data');
  });

  it('marks private and teaserless on_request items as hidden in public view', () => {
    const privRes = resolveReference('it_d07edbee', {
      ownerCardA: noraCard,
      publicViewA: publicNora,
      modeA: 'public',
      ownerCardB: felixCard,
      publicViewB: publicFelix,
      modeB: 'public',
    });
    assert.equal(privRes.found, true);
    assert.equal(privRes.visibility, 'hidden');
    assert.equal(privRes.title, null);

    const teaserlessRes = resolveReference('it_9fc88dfe', {
      ownerCardA: noraCard,
      publicViewA: publicNora,
      modeA: 'public',
      ownerCardB: felixCard,
      publicViewB: publicFelix,
      modeB: 'public',
    });
    assert.equal(teaserlessRes.found, true);
    assert.equal(teaserlessRes.visibility, 'hidden');
    assert.equal(teaserlessRes.title, null);
  });

  it('returns unknown visibility for nonexistent item id', () => {
    const res = resolveReference('it_00000000', {
      ownerCardA: noraCard,
      publicViewA: publicNora,
      modeA: 'owner',
      ownerCardB: felixCard,
      publicViewB: publicFelix,
      modeB: 'owner',
    });
    assert.equal(res.found, false);
    assert.equal(res.visibility, 'unknown');
  });
});
