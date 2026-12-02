/**
 * Tests for the pure track logic in signalk-track-card.js (run with `node --test tests/js`).
 *
 * The card is a browser module, so it is evaluated in a sandbox with stub DOM globals;
 * its top-level helper functions then become sandbox properties.
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const CARD = path.join(__dirname, '..', '..', 'custom_components', 'signalk_ha', 'www', 'signalk-track-card.js');

// Arrays built inside the sandbox have the sandbox's Array prototype, which
// deepStrictEqual treats as different; copy them into this realm before comparing.
const plain = v => JSON.parse(JSON.stringify(v));

function loadCard() {
  const sandbox = { HTMLElement: class {}, customElements: { get: () => true }, window: {}, console };
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(CARD, 'utf8'), sandbox);
  return sandbox;
}

const card = loadCard();
const H = 3600000;
const t0 = Date.UTC(2026, 0, 1);
// Point helper: hours after t0 at lat/lon.
const pt = (h, lat, lon) => ({ t: new Date(t0 + h * H), lat, lon });
// One nautical mile of latitude in degrees.
const NM = 1 / 60;

const DEFAULTS = {
  from: '2000-01-01T00:00:00Z', resolution: 900, min_move_m: 100, max_speed_kn: 30, stop_hours: 3,
  stop_radius_m: 250, refresh_minutes: 15, anchor_refresh_seconds: 30, fit: 'trip',
};

test('parsePositionRows reads [lon, lat] pairs and position objects, skipping empty rows', () => {
  // signalk-parquet response shape as observed on a real server.
  const rows = card.parsePositionRows({
    data: [
      ['2026-11-30T00:00:00Z', [-76.06032, 36.64464]],
      ['2026-11-30T00:15:00Z', { longitude: -76.1, latitude: 36.7 }],
      ['2026-11-30T00:30:00Z', null],
      ['2026-11-30T00:45:00Z', [null, null]],
    ],
  });
  assert.equal(rows.length, 2);
  assert.deepEqual([rows[0].lat, rows[0].lon], [36.64464, -76.06032]);
  assert.equal(rows[0].t.toISOString(), '2026-11-30T00:00:00.000Z');
  assert.deepEqual([rows[1].lat, rows[1].lon], [36.7, -76.1]);
});

test('parsePositionRows tolerates a missing body', () => {
  assert.equal(card.parsePositionRows(null).length, 0);
  assert.equal(card.parsePositionRows({}).length, 0);
});

test('mergeRows replaces rows from `since` on and appends new ones', () => {
  const rows = [pt(0, 1, 1), pt(0.25, 1, 1), pt(0.5, 1, 1)];
  const fresh = [pt(0.5, 2, 2), pt(0.75, 3, 3)];
  const merged = card.mergeRows(rows, fresh, rows[2].t);
  assert.deepEqual(plain(merged.map(r => r.lat)), [1, 1, 2, 3]);
});

test('mergeRows with an empty refresh keeps the newest row', () => {
  const rows = [pt(0, 1, 1), pt(0.25, 1, 1)];
  assert.equal(card.mergeRows(rows, [], rows[1].t).length, 1);
});

test('distanceM: one minute of latitude is one nautical mile', () => {
  assert.ok(Math.abs(card.distanceM(pt(0, 0, 0), pt(0, NM, 0)) - 1852) < 2);
  assert.equal(card.distanceM(pt(0, 10, 10), pt(0, 10, 10)), 0);
});

test('distanceM crosses the antimeridian the short way', () => {
  // Fiji to Tonga direction: 179.9E to 179.9W is 0.2 degrees of longitude.
  const d = card.distanceM(pt(0, -17, 179.9), pt(0, -17, -179.9));
  assert.ok(d > 20000 && d < 22000, `got ${d}`);
  assert.equal(Math.round(card.distanceM(pt(0, -17, -179.9), pt(0, -17, 179.9))), Math.round(d));
});

test('sailedNm skips logger outages longer than 48 h', () => {
  const pts = [pt(0, 0, 0), pt(1, NM, 0), pt(100, 2 * NM, 0)];
  assert.ok(Math.abs(card.sailedNm(pts) - 1) < 0.01);
  assert.equal(card.sailedNm([]), 0);
  assert.equal(card.sailedNm([pt(0, 0, 0)]), 0);
});

test('cleanTrack drops a single GPS jump but keeps a real passage', () => {
  // 15-minute samples at 6 kn, with one sample 50 nm off course.
  const raw = [pt(0, 0, 0), pt(0.25, 1.5 * NM, 0), pt(0.5, 50 * NM, 0), pt(0.75, 4.5 * NM, 0), pt(1, 6 * NM, 0)];
  const { filtered, drawn } = card.cleanTrack(raw, DEFAULTS);
  assert.deepEqual(plain(filtered.map(p => p.lat)), [0, 1.5 * NM, 4.5 * NM, 6 * NM]);
  assert.equal(drawn.length, 4);
});

test('cleanTrack thins points closer than min_move_m but keeps the newest', () => {
  // At anchor: samples within a few metres of each other.
  const raw = [pt(0, 0, 0), pt(0.25, 0.00001, 0), pt(0.5, 0.00002, 0)];
  const { filtered, drawn } = card.cleanTrack(raw, DEFAULTS);
  assert.equal(filtered.length, 3);
  assert.equal(drawn.length, 2);
  assert.ok(drawn[0] === raw[0] && drawn[1] === raw[2]);
  assert.deepEqual(plain(card.cleanTrack([], DEFAULTS)), { filtered: [], drawn: [] });
});

// Realistic day: 4 h at anchor, 2 h sailing 12 nm north, 4 h at anchor again.
function anchorSailAnchor() {
  const pts = [];
  for (let h = 0; h <= 4; h += 0.25) pts.push(pt(h, 0, 0));
  for (let h = 4.25; h <= 6; h += 0.25) pts.push(pt(h, (h - 4) * 6 * NM, 0));
  for (let h = 6.25; h <= 10; h += 0.25) pts.push(pt(h, 12 * NM, 0));
  return pts;
}

test('findStays finds both anchorages with their time span', () => {
  const stays = card.findStays(anchorSailAnchor(), DEFAULTS);
  assert.equal(stays.length, 2);
  assert.equal(stays[0].from.getTime(), t0);
  assert.equal(stays[0].to.getTime(), t0 + 4 * H);
  assert.ok(Math.abs(stays[1].lat - 12 * NM) < 1e-9);
});

test('findStays ignores stops shorter than stop_hours', () => {
  const pts = [pt(0, 0, 0), pt(1, 0, 0), pt(2, 10 * NM, 0)];
  assert.equal(card.findStays(pts, DEFAULTS).length, 0);
});

test('computeLegs measures the passage between stays', () => {
  const pts = anchorSailAnchor();
  const stays = card.findStays(pts, DEFAULTS);
  const legs = card.computeLegs(pts, stays);
  assert.equal(legs.length, 1);
  assert.ok(Math.abs(legs[0].nm - 12) < 0.05, `got ${legs[0].nm}`);
  // From the last anchored sample (4 h) to the first sample of the next stay (6 h).
  assert.equal(legs[0].hours, 2);
  assert.equal(legs[0].to, stays[1]);
});

test('computeLegs drops legs under 0.5 nm and ends the last leg at the newest point', () => {
  const pts = anchorSailAnchor();
  // Leave the second anchorage and motor 0.2 nm: too short to be a leg.
  pts.push(pt(10.25, 12.2 * NM, 0));
  const legs = card.computeLegs(pts, card.findStays(pts, DEFAULTS));
  assert.equal(legs.length, 1);
});

test('validateConfig accepts the defaults', () => {
  assert.equal(card.validateConfig({ ...DEFAULTS }).refresh_minutes, 15);
});

for (const [key, value] of [
  ['refresh_minutes', 0],
  ['refresh_minutes', '15'],
  ['refresh_minutes', NaN],
  ['anchor_refresh_seconds', 1],
  ['resolution', 0],
  ['stop_radius_m', -1],
  ['min_move_m', Infinity],
]) {
  test(`validateConfig rejects ${key} = ${String(value)}`, () => {
    assert.throws(() => card.validateConfig({ ...DEFAULTS, [key]: value }), new RegExp(key));
  });
}

test('validateConfig rejects an unparseable from and an unknown fit', () => {
  assert.throws(() => card.validateConfig({ ...DEFAULTS, from: 'last summer' }), /from/);
  assert.throws(() => card.validateConfig({ ...DEFAULTS, fit: 'world' }), /fit/);
});
