import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import assert from 'node:assert/strict';

import {
  classifyEventLane,
  createPlayerState,
  getEventTypeMeta,
  getLastEventSeq,
  getVisibleEvents,
  groupEventsByRound,
  parseTranscriptJsonl,
  playerAppendEvents,
  playerPause,
  playerPlay,
  playerSeek,
  playerSetSpeed,
  playerStepBack,
  playerStepForward,
  playerTick,
} from '../lib/transcript.js';

function loadText(relativeToFixtures) {
  const url = new URL(`../../fixtures/${relativeToFixtures}`, import.meta.url);
  return readFileSync(url, 'utf8');
}

const teammateEvents = parseTranscriptJsonl(loadText('sample_run/teammate/transcript.jsonl'));
const serviceEvents = parseTranscriptJsonl(loadText('sample_run/service/transcript.jsonl'));

describe('transcript: parsing and round/lane grouping', () => {
  it('parses both sample transcripts cleanly and skips blank/malformed lines', () => {
    assert.equal(teammateEvents.length, 19);
    assert.equal(serviceEvents.length, 18);

    const mixed = parseTranscriptJsonl('{"seq":0,"text":"ok"}\n\nnot-json\n{"seq":1,"text":"also ok"}\n');
    assert.equal(mixed.length, 2);
  });

  it('groups teammate transcript into rounds 0..3 with normative round questions', () => {
    const groups = groupEventsByRound(teammateEvents, 'nora', 'felix');
    assert.deepEqual(
      groups.map((g) => g.round),
      [0, 1, 2, 3],
    );
    assert.equal(groups[1].question, 'What do we have in common?');
    assert.equal(groups[2].question, 'What is missing?');
    assert.equal(groups[3].question, 'What could we build together?');

    const totalGrouped = groups.reduce((acc, g) => acc + g.events.length, 0);
    assert.equal(totalGrouped, 19);
  });

  it('classifies agent A left, matchmaker center, agent B right, and system/owner/service as center lines', () => {
    assert.deepEqual(classifyEventLane({ from: 'agent:nora' }, 'nora', 'felix'), {
      lane: 'left',
      isCenterLine: false,
      actorKind: 'agent_a',
    });
    assert.deepEqual(classifyEventLane({ from: 'agent:felix' }, 'nora', 'felix'), {
      lane: 'right',
      isCenterLine: false,
      actorKind: 'agent_b',
    });
    assert.deepEqual(classifyEventLane({ from: 'matchmaker' }, 'nora', 'felix'), {
      lane: 'center',
      isCenterLine: false,
      actorKind: 'matchmaker',
    });
    assert.deepEqual(classifyEventLane({ from: 'system' }, 'nora', 'felix'), {
      lane: 'center',
      isCenterLine: true,
      actorKind: 'system',
    });
    assert.deepEqual(classifyEventLane({ from: 'owner:felix' }, 'nora', 'felix'), {
      lane: 'center',
      isCenterLine: true,
      actorKind: 'owner',
    });
    assert.deepEqual(classifyEventLane({ from: 'service:geo-lab' }, 'aiclub', 'geo-lab'), {
      lane: 'center',
      isCenterLine: true,
      actorKind: 'service',
    });
  });

  it('places service events in center lines and aiclub agent events in left lane on service transcript', () => {
    const groups = groupEventsByRound(serviceEvents, 'aiclub', 'geo-lab');
    const flat = groups.flatMap((g) => g.events);
    const serviceCardEv = flat.find((e) => e.seq === 1);
    assert.equal(serviceCardEv.lane, 'center');
    assert.equal(serviceCardEv.isCenterLine, true);

    const toolCallEv = flat.find((e) => e.seq === 5);
    assert.equal(toolCallEv.type, 'tool_call');
    assert.equal(toolCallEv.lane, 'left');
    assert.equal(toolCallEv.isCenterLine, false);
  });

  it('handles unknown event types and empty transcripts gracefully', () => {
    assert.deepEqual(groupEventsByRound([], 'nora', 'felix'), []);
    const meta = getEventTypeMeta('custom_future_event');
    assert.equal(meta.label, 'Custom future event');
    assert.equal(meta.tone, 'neutral');
  });
});

describe('transcript: player state machine', () => {
  it('steps forward and backward within bounds', () => {
    let st = createPlayerState(teammateEvents, { startAtEnd: false });
    assert.equal(st.position, 0);
    assert.equal(getVisibleEvents(st).length, 0);

    st = playerStepForward(st);
    assert.equal(st.position, 1);
    assert.equal(getVisibleEvents(st)[0].seq, 0);

    st = playerStepBack(st);
    assert.equal(st.position, 0);

    // Stepping back below 0 clamps at 0
    st = playerStepBack(st);
    assert.equal(st.position, 0);
  });

  it('plays to the end and stops automatically when done', () => {
    const shortEvents = teammateEvents.slice(0, 3);
    let st = createPlayerState(shortEvents, { startAtEnd: false });
    st = playerPlay(st);
    assert.equal(st.playing, true);

    st = playerTick(st);
    assert.equal(st.position, 1);
    assert.equal(st.playing, true);

    st = playerTick(st);
    assert.equal(st.position, 2);
    assert.equal(st.playing, true);

    st = playerTick(st);
    assert.equal(st.position, 3);
    assert.equal(st.playing, false);

    // Calling play again at the end restarts from 0
    st = playerPlay(st);
    assert.equal(st.position, 0);
    assert.equal(st.playing, true);
  });

  it('pauses, seeks with clamping, and changes speed', () => {
    let st = createPlayerState(teammateEvents, { startAtEnd: false });
    st = playerPlay(st);
    st = playerPause(st);
    assert.equal(st.playing, false);

    st = playerSeek(st, 10);
    assert.equal(st.position, 10);
    assert.equal(getVisibleEvents(st).length, 10);

    st = playerSeek(st, 999);
    assert.equal(st.position, 19);

    st = playerSeek(st, -5);
    assert.equal(st.position, 0);

    st = playerSetSpeed(st, 2);
    assert.equal(st.speed, 2);
  });

  it('appends live events, deduplicates by seq, and auto-follows until paused or done', () => {
    let st = createPlayerState([], { startAtEnd: false, live: true });
    assert.equal(getLastEventSeq(st.events), -1);

    st = playerAppendEvents(st, teammateEvents.slice(0, 2), { done: false });
    assert.equal(st.events.length, 2);
    assert.equal(st.position, 2);
    assert.equal(st.live, true);
    assert.equal(getLastEventSeq(st.events), 1);

    // Duplicate seq 1 is ignored; seq 2 is appended
    st = playerAppendEvents(st, teammateEvents.slice(1, 3), { done: false });
    assert.equal(st.events.length, 3);
    assert.equal(st.position, 3);

    // Seeking backwards pauses live auto-follow so user can inspect earlier step
    st = playerSeek(st, 1);
    st = playerAppendEvents(st, teammateEvents.slice(3, 5), { done: true });
    assert.equal(st.events.length, 5);
    assert.equal(st.position, 1);
    assert.equal(st.done, true);
    assert.equal(st.live, false);
  });
});
