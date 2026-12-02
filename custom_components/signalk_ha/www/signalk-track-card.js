/**
 * Signal K track card: draws the vessel's voyage from the Signal K v2 History API
 * (e.g. the signalk-parquet plugin) on the Home Assistant map.
 *
 * Data comes through the signalk_ha websocket commands, so the browser never
 * talks to Signal K directly. That keeps the integration's access token server
 * side and works wherever the Home Assistant frontend works.
 *
 * Configuration (all optional):
 *   type: custom:signalk-track-card
 *   entity: geo_location.ona_position   live position marker; also selects the Signal K entry
 *   entry_id: <config entry id>         selects the Signal K entry when no entity is given
 *   from: 2024-01-01T00:00:00Z          start of the voyage (default: all recorded history)
 *   resolution: 900                     seconds per history sample (signalk-parquet
 *                                       records position about every 15 minutes)
 *   min_move_m: 100                     drop points closer than this to the previous one
 *   max_speed_kn: 30                    drop single outliers implying a faster speed
 *   stop_hours: 3 / stop_radius_m: 250  stay detection
 *   year_colors: {2024: '#e53935'}      track colour per year
 *   seamarks: true                      OpenSeaMap seamark overlay
 *   anchor: true                        anchor alarm circle from navigation.anchor
 *   anchor_refresh_seconds: 30          anchor poll interval while an alarm is armed
 *   refresh_minutes: 15                 how often newer positions are fetched
 *   geocode: false                      name stays via OpenStreetMap Nominatim (sends stay
 *                                       coordinates to nominatim.openstreetmap.org)
 *   stop_names: {"54.330,10.172": "Kiel"}  fixed stay names keyed by lat,lon at 3 decimals
 *   fit: trip | position                initial view
 *   title: Voyage                       track name shown in map tooltips
 */

// Keep in sync with the error codes in websocket.py.
const ERR_HISTORY_UNAVAILABLE = 'history_unavailable';
const ERR_AUTH_REQUIRED = 'auth_required';
const ERR_TOO_LARGE = 'too_large';

// Without an armed anchor alarm, only check now and then whether one was set.
const ANCHOR_IDLE_SECONDS = 300;
// First retry after a failed initial load; doubles up to refresh_minutes.
const FIRST_RETRY_MS = 10000;

const NAME_CACHE_KEY = 'signalk-track-card-names';

// Card chrome only. Popups live inside ha-map's shadow root, where this sheet
// does not apply, so they keep inline styles.
const STYLE = `
.sktc-card { height: 100%; min-height: 400px; overflow: hidden; position: relative; }
.sktc-map { display: block; height: 100%; min-height: 400px; }
.sktc-panel {
  background: var(--card-background-color, #fff);
  color: var(--primary-text-color);
  box-shadow: 0 2px 6px rgba(0, 0, 0, .25);
}
.sktc-bar {
  position: absolute; left: 56px; top: 12px; z-index: 1000;
  display: flex; gap: 8px; flex-wrap: wrap; max-width: calc(100% - 116px);
}
.sktc-chip {
  display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 12px;
  border: none; border-radius: 16px; cursor: pointer; font: inherit; font-size: 13px; font-weight: 500;
  transition: background-color .15s, color .15s;
}
.sktc-chip ha-icon { --mdc-icon-size: 18px; }
.sktc-chip:hover { background: var(--secondary-background-color); }
.sktc-chip.on { background: var(--primary-color); color: var(--text-primary-color, #fff); }
.sktc-chip:focus-visible, .sktc-icon-btn:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
.sktc-chip[hidden] { display: none; }
.sktc-legend {
  position: absolute; left: 12px; bottom: 12px; z-index: 1000; max-width: calc(100% - 72px);
  display: flex; flex-wrap: wrap; align-items: center; gap: 4px 14px;
  padding: 6px 12px; border-radius: 12px; font-size: 12px; pointer-events: none;
}
.sktc-legend:empty { display: none; }
.sktc-legend .err { color: var(--error-color, #db4437); --mdc-icon-size: 16px; }
.sktc-item { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.sktc-sw { width: 14px; height: 4px; border-radius: 2px; }
.sktc-muted { color: var(--secondary-text-color); }
.sktc-log {
  position: absolute; right: 12px; top: 56px; bottom: 12px; width: min(360px, calc(100% - 24px));
  z-index: 1001; display: flex; flex-direction: column; overflow: hidden;
  border-radius: var(--ha-card-border-radius, 12px); font-size: 13px;
}
.sktc-log[hidden] { display: none; }
.sktc-log-head {
  display: flex; align-items: center; gap: 8px; padding: 10px 6px 10px 16px;
  border-bottom: 1px solid var(--divider-color);
}
.sktc-log-title { flex: 1; font-size: 15px; font-weight: 500; }
.sktc-log-title div { font-size: 12px; font-weight: 400; color: var(--secondary-text-color); }
.sktc-icon-btn {
  display: inline-flex; padding: 8px; border: none; border-radius: 50%; cursor: pointer;
  background: none; color: var(--secondary-text-color);
}
.sktc-icon-btn:hover { background: var(--secondary-background-color); }
.sktc-log-body { flex: 1; overflow: auto; }
.sktc-year {
  position: sticky; top: 0; z-index: 1; display: flex; justify-content: space-between;
  padding: 10px 16px 6px 13px; border-left: 3px solid; font-size: 12px; font-weight: 600;
  background: var(--card-background-color, #fff);
}
.sktc-leg { padding: 8px 16px; border-bottom: 1px solid var(--divider-color); cursor: pointer; }
.sktc-leg:hover { background: var(--secondary-background-color); }
.sktc-leg.sel { background: rgba(var(--rgb-primary-color, 3, 169, 244), .14); }
.sktc-leg-title { font-weight: 500; }
.sktc-leg-meta { margin-top: 2px; font-size: 12px; color: var(--secondary-text-color); }
.sktc-empty { padding: 24px 16px; text-align: center; color: var(--secondary-text-color); }
@media (max-width: 520px) {
  .sktc-chip { padding: 0 9px; }
  .sktc-chip .lbl { display: none; }
}
`;

const PALETTE = ['#e53935', '#1e88e5', '#43a047', '#fb8c00', '#8e24aa', '#00acc1', '#fdd835', '#6d4c41'];
// Gaps longer than this are data outages (logger off), not sailed distance.
const MAX_GAP_HOURS = 48;

/**
 * Parse a History API response for a single navigation.position column.
 * signalk-parquet returns the position as a GeoJSON-ordered pair; the object form
 * is accepted too. Rows without a position are skipped.
 * Example: ["2026-11-30T00:00:00Z", [-76.06032, 36.64464]]  -> {t, lat: 36.64464, lon: -76.06032}
 *          ["2026-11-30T00:00:00Z", {"longitude": -76.06032, "latitude": 36.64464}] -> same
 */
function parsePositionRows(json) {
  const rows = [];
  for (const x of (json && json.data) || []) {
    const v = x[1];
    const lon = Array.isArray(v) ? v[0] : v && v.longitude;
    const lat = Array.isArray(v) ? v[1] : v && v.latitude;
    if (lat != null && lon != null) rows.push({ t: new Date(x[0]), lat, lon });
  }
  return rows;
}

/**
 * Merge a refresh fetched from `since` into the loaded rows: rows at or after
 * `since` are replaced by the fresh ones (the newest bucket may have changed while
 * it was still filling), older rows are kept.
 * Example: rows 10:00,10:15,10:30 + fresh 10:30,10:45 since 10:30 -> 10:00,10:15,10:30,10:45
 */
function mergeRows(rows, fresh, since) {
  return rows.filter(r => r.t < since).concat(fresh.filter(r => r.t >= since));
}

/**
 * Ground distance in metres (equirectangular; accurate for the short steps between
 * history samples). The longitude difference wraps, so crossing the antimeridian
 * counts the short way round.
 * Example: {lat: -17, lon: 179.9} -> {lat: -17, lon: -179.9} is about 21 km, not 38,000 km.
 */
function distanceM(a, b) {
  const R = 6371000, rad = Math.PI / 180;
  const dLon = ((b.lon - a.lon + 540) % 360) - 180;
  const dl = (b.lat - a.lat) * rad, dn = dLon * rad * Math.cos(((a.lat + b.lat) / 2) * rad);
  return R * Math.hypot(dl, dn);
}

/** Nautical miles along consecutive points, skipping logger outages longer than MAX_GAP_HOURS. */
function sailedNm(pts) {
  let m = 0;
  for (let i = 1; i < pts.length; i++) {
    if ((pts[i].t - pts[i - 1].t) / 3600000 < MAX_GAP_HOURS) m += distanceM(pts[i - 1], pts[i]);
  }
  return m / 1852;
}

/**
 * Drop single-sample GPS jumps, then thin the series for drawing.
 * `filtered` keeps every plausible point (stays and legs use it); `drawn` keeps only
 * points more than min_move_m apart, plus the last one.
 * A jump is a point reached and left faster than max_speed_kn.
 */
function cleanTrack(raw, { max_speed_kn, min_move_m }) {
  const kn = (a, b) => distanceM(a, b) / 1852 / Math.max((b.t - a.t) / 3600000, 1 / 60);
  const filtered = [];
  for (let i = 0; i < raw.length; i++) {
    const p = raw[i], prev = filtered[filtered.length - 1], next = raw[i + 1];
    if (prev && next && kn(prev, p) > max_speed_kn && kn(p, next) > max_speed_kn) continue;
    filtered.push(p);
  }
  const drawn = [];
  for (const p of filtered) {
    const last = drawn[drawn.length - 1];
    if (!last || distanceM(last, p) > min_move_m) drawn.push(p);
  }
  if (filtered.length && drawn[drawn.length - 1] !== filtered[filtered.length - 1]) drawn.push(filtered[filtered.length - 1]);
  return { filtered, drawn };
}

/**
 * A stay is a run of points within stop_radius_m of their running centroid lasting at
 * least stop_hours. Returns {lat, lon, from, to, i0, i1} with indexes into `pts`.
 */
function findStays(pts, { stop_radius_m, stop_hours }) {
  const res = [];
  let i = 0;
  while (i < pts.length) {
    let j = i, sLat = pts[i].lat, sLon = pts[i].lon, n = 1;
    while (j + 1 < pts.length && distanceM({ lat: sLat / n, lon: sLon / n }, pts[j + 1]) < stop_radius_m) {
      j++; sLat += pts[j].lat; sLon += pts[j].lon; n++;
    }
    if ((pts[j].t - pts[i].t) >= stop_hours * 3600000) {
      res.push({ lat: sLat / n, lon: sLon / n, from: pts[i].t, to: pts[j].t, i0: i, i1: j });
    }
    i = j + 1;
  }
  return res;
}

/** Legs run from one stay to the next (the last one to the newest point); legs under 0.5 nm are dropped. */
function computeLegs(pts, stays) {
  const legs = [];
  for (let k = 0; k < stays.length; k++) {
    const a = stays[k], b = stays[k + 1];
    const end = b ? b.i0 : pts.length - 1;
    if (end <= a.i1) continue;
    const seg = pts.slice(a.i1, end + 1);
    const nm = sailedNm(seg);
    if (nm < 0.5) continue;
    const hours = (seg[seg.length - 1].t - seg[0].t) / 3600000;
    legs.push({ from: a, to: b || null, start: seg[0].t, end: seg[seg.length - 1].t, nm, hours, kn: hours > 0 ? nm / hours : 0, pts: seg });
  }
  return legs;
}

// Numeric options and their minimum. A refresh interval of 0 or NaN would make
// setInterval hammer Signal K, so bad values fail loudly in the card editor.
const NUMERIC_OPTIONS = {
  resolution: 1,
  min_move_m: 0,
  max_speed_kn: 1,
  stop_hours: 0.1,
  stop_radius_m: 1,
  refresh_minutes: 1,
  anchor_refresh_seconds: 5,
};

/** Throws on invalid options so Lovelace shows its error card instead of a misbehaving map. */
function validateConfig(c) {
  for (const [key, min] of Object.entries(NUMERIC_OPTIONS)) {
    const v = c[key];
    if (typeof v !== 'number' || !Number.isFinite(v) || v < min) {
      throw new Error(`signalk-track-card: ${key} must be a number >= ${min}`);
    }
  }
  if (Number.isNaN(new Date(c.from).getTime())) throw new Error('signalk-track-card: from must be an ISO 8601 date');
  if (c.fit !== 'trip' && c.fit !== 'position') throw new Error("signalk-track-card: fit must be 'trip' or 'position'");
  return c;
}

class SignalKTrackCard extends HTMLElement {
  static getStubConfig(hass) {
    const entity = Object.keys(hass.states).find(id => id.startsWith('geo_location.') && hass.entities?.[id]?.platform === 'signalk_ha');
    return entity ? { entity } : {};
  }

  setConfig(c) {
    const next = validateConfig(Object.assign({
      // Days without data cost the provider nothing, so default to everything recorded.
      from: '2000-01-01T00:00:00Z',
      resolution: 900,
      min_move_m: 100,
      max_speed_kn: 30,
      stop_hours: 3,
      stop_radius_m: 250,
      refresh_minutes: 15,
      anchor_refresh_seconds: 30,
      seamarks: true,
      anchor: true,
      geocode: false,
      stop_names: {},
      fit: 'trip',
      title: 'Voyage',
    }, c || {}));
    const changed = this._c && JSON.stringify(next) !== JSON.stringify(this._c);
    this._c = next;
    // The editor preview reconfigures the same element; rebuild so entity, range and
    // intervals take effect instead of waiting for a page reload.
    if (changed && this._map) {
      this._teardown();
      if (this._hass) this._init();
    }
  }

  // Drop the map and all state; in-flight requests of the old setup see the new
  // generation and discard their results.
  _teardown() {
    this._gen = (this._gen || 0) + 1;
    this._stopTimers();
    this.replaceChildren();
    this._map = this._log = this._info = null;
    this._busy = this._ready = this._loading = this._logOpen = false;
    this._rows = this._styleHooked = this._anchorPos = this._anchorGeo = null;
    this._selLeg = undefined;
    this._retryDelay = 0;
  }

  set hass(h) {
    this._hass = h;
    if (!this._map) { this._init(); return; }
    this._map.hass = h;
    const live = this._livePos();
    if ((live ? live.join(',') : null) !== this._liveKey) this._drawLiveTail();
  }

  getCardSize() { return 8; }
  getGridOptions() { return { columns: 'full', rows: 8, min_rows: 4 }; }

  connectedCallback() {
    // Before the first load finishes, _init starts the timers itself.
    if (!this._ready) return;
    this._startTimers();
    this._refresh();
    // ha-map rebuilds its map on reconnect, dropping the custom layers.
    this._afterEngine(() => { this._drawStops(); this._ensureLayers(); });
  }

  disconnectedCallback() {
    this._stopTimers();
  }

  // ---------- Setup ----------
  async _init() {
    if (this._busy) return;
    this._busy = true;
    const gen = this._gen;
    if (!customElements.get('ha-map')) {
      try {
        // ha-map is lazy loaded; creating a map card forces its definition.
        const helpers = await window.loadCardHelpers();
        const tmp = await helpers.createCardElement({ type: 'map', entities: this._c.entity ? [this._c.entity] : [] });
        tmp.hass = this._hass;
        await customElements.whenDefined('ha-map');
      } catch (e) {
        this._busy = false; // Let the next hass update try again.
        throw e;
      }
      if (gen !== this._gen) return;
    }
    const style = document.createElement('style');
    style.textContent = STYLE;
    const card = document.createElement('ha-card');
    card.className = 'sktc-card';
    const m = document.createElement('ha-map');
    m.className = 'sktc-map';
    m.entities = this._c.entity ? [{ entity_id: this._c.entity, color: '#e53935', focus: true }] : [];
    // Until the voyage loads, a close zoom shows nothing but open water.
    m.zoom = this._c.fit === 'position' ? 14 : 3;
    m.autoFit = false;
    m.hass = this._hass;

    const legend = document.createElement('div');
    legend.className = 'sktc-legend sktc-panel';
    this._info = legend;
    this._notice('Loading voyage from Signal K ...');

    const bar = document.createElement('div');
    bar.className = 'sktc-bar';
    const mkChip = (icon, label, title, fn) => {
      const b = document.createElement('button');
      b.className = 'sktc-chip sktc-panel';
      b.title = title;
      b.innerHTML = `<ha-icon icon="${icon}"></ha-icon><span class="lbl">${this._esc(label)}</span>`;
      b.addEventListener('click', fn);
      bar.appendChild(b);
      return b;
    };
    mkChip('mdi:map-marker-path', 'Voyage', 'Show the whole voyage', () => this._fitTrip());
    if (this._c.entity) mkChip('mdi:sail-boat', 'Boat', 'Center on the current position', () => this._fitBoat());
    this._btnAnchor = mkChip('mdi:anchor', 'Anchor', 'Show the anchor alarm circle', () => this._fitAnchor());
    this._btnAnchor.hidden = true;
    this._btnSea = mkChip('mdi:lighthouse-on', 'Seamarks', 'Toggle OpenSeaMap seamarks', () => { this._seaOn = !this._seaOn; this._ensureLayers(); this._styleBtns(); });
    this._btnLog = mkChip('mdi:notebook-outline', 'Log', 'Show the log of legs', () => this._toggleLog());

    const log = document.createElement('div');
    log.className = 'sktc-log sktc-panel';
    log.hidden = true;

    card.append(m, legend, bar, log);
    this.style.display = 'block';
    this.style.height = '100%';
    this.append(style, card);
    this._map = m;
    this._log = log;
    this._seaOn = !!this._c.seamarks;
    this._styleBtns();
    this._names = this._loadNameCache();
    await this._load(true);
    if (gen !== this._gen) return;
    this._ready = true;
    this._startTimers();
  }

  // Idempotent, and a no-op while detached: the first load may finish after the
  // card was removed or re-attached.
  _startTimers() {
    // Leaves a pending first-load retry alone; only _stopTimers cancels that.
    clearInterval(this._timer);
    clearTimeout(this._aTimer);
    this._timer = this._aTimer = null;
    if (!this.isConnected) return;
    this._timer = setInterval(() => this._refresh(), this._c.refresh_minutes * 60000);
    if (this._c.anchor) this._pollAnchor();
  }

  _stopTimers() {
    clearInterval(this._timer);
    clearTimeout(this._aTimer);
    clearTimeout(this._retryTimer);
    this._timer = this._aTimer = this._retryTimer = null;
  }

  // Poll the anchor alarm every anchor_refresh_seconds while one is armed; otherwise
  // every ANCHOR_IDLE_SECONDS, so boats without the anchor alarm plugin cost little.
  async _pollAnchor() {
    const gen = this._gen;
    await this._loadAnchor();
    if (gen !== this._gen || !this.isConnected || !this._timer) return;
    const seconds = this._anchorPos ? this._c.anchor_refresh_seconds : Math.max(this._c.anchor_refresh_seconds, ANCHOR_IDLE_SECONDS);
    clearTimeout(this._aTimer);
    this._aTimer = setTimeout(() => this._pollAnchor(), seconds * 1000);
  }

  // Until the first load succeeds (e.g. the entry is still starting after a Home
  // Assistant restart), retry with backoff instead of waiting a full refresh interval.
  _scheduleRetry() {
    clearTimeout(this._retryTimer);
    if (!this.isConnected) return;
    this._retryDelay = Math.min(this._retryDelay ? this._retryDelay * 2 : FIRST_RETRY_MS, this._c.refresh_minutes * 60000);
    this._retryTimer = setTimeout(() => this._load(true), this._retryDelay);
  }

  _styleBtns() {
    if (this._btnSea) this._btnSea.classList.toggle('on', !!this._seaOn);
    if (this._btnLog) this._btnLog.classList.toggle('on', !!this._logOpen);
  }

  _toggleLog() {
    this._logOpen = !this._logOpen;
    this._renderLog();
    this._styleBtns();
  }

  _notice(text, error = false) {
    const icon = error ? '<ha-icon class="err" icon="mdi:alert-circle-outline"></ha-icon>' : '';
    this._info.innerHTML = `<span class="sktc-item">${icon}${this._esc(text)}</span>`;
  }

  _renderLegend(count) {
    if (!count) { this._notice('No positions recorded in the selected period.'); return; }
    const years = (this._yearStats || []).map(y =>
      `<span class="sktc-item"><span class="sktc-sw" style="background:${this._esc(y.color)}"></span>${y.year} <span class="sktc-muted">${y.nm.toFixed(0)} nm</span></span>`).join('');
    this._info.innerHTML = `${years}`
      + `<span class="sktc-item"><span class="sktc-muted">Stays</span> ${this._stopList.length}</span>`
      + `<span class="sktc-item"><span class="sktc-muted">Total</span> ${this._totalNm.toFixed(0)} nm</span>`;
  }

  _esc(s) { return String(s).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch])); }

  _lang() { return (this._hass && (this._hass.locale?.language || this._hass.language)) || undefined; }
  _fmtDate(d) { return d.toLocaleDateString(this._lang()); }

  // ---------- Data ----------
  _target() {
    if (this._c.entry_id) return { entry_id: this._c.entry_id };
    if (this._c.entity) return { entity_id: this._c.entity };
    return {};
  }

  // Fetch-and-parse positions recorded at or after `from` (ISO string).
  async _fetch(from) {
    const j = await this._hass.callWS({
      type: 'signalk_ha/history/values',
      ...this._target(),
      paths: ['navigation.position:first'],
      from,
      resolution: this._c.resolution,
    });
    return parsePositionRows(j);
  }

  async _load(first) {
    if (this._loading) return;
    this._loading = true;
    const gen = this._gen;
    let rows;
    try {
      rows = await this._fetch(new Date(this._c.from).toISOString());
    } catch (e) {
      if (gen !== this._gen) return;
      if (e && e.code === ERR_HISTORY_UNAVAILABLE) this._notice('Signal K History API not available. Install a history provider such as the signalk-parquet plugin.', true);
      else if (e && e.code === ERR_AUTH_REQUIRED) this._notice('Signal K rejected the access token. Re-authorize the Signal K integration.', true);
      else if (e && e.code === ERR_TOO_LARGE) this._notice('Too much history for one request. Set a later "from" or a larger "resolution".', true);
      else this._notice('Signal K history unavailable: ' + ((e && e.message) || e), true);
      if (!this._rows) this._scheduleRetry();
      return;
    } finally {
      if (gen === this._gen) this._loading = false;
    }
    if (gen !== this._gen) return;
    this._rows = rows;
    this._retryDelay = 0;
    this._rebuild();
    if (first) {
      await new Promise(res => setTimeout(res, 300));
      if (this._c.fit === 'trip') this._fitTrip();
    }
  }

  // Past history does not change, so a refresh only fetches from the newest
  // bucket on (that bucket may still be filling) and merges it in.
  async _refresh() {
    if (!this._rows) return this._load(false);
    if (this._loading) return;
    const last = this._rows[this._rows.length - 1];
    const since = last ? last.t : new Date(this._c.from);
    this._loading = true;
    const gen = this._gen;
    let fresh;
    try {
      fresh = await this._fetch(since.toISOString());
    } catch (e) {
      return; // Keep the drawn track; the next refresh retries.
    } finally {
      if (gen === this._gen) this._loading = false;
    }
    if (gen !== this._gen) return;
    this._rows = mergeRows(this._rows, fresh, since);
    this._rebuild();
  }

  // Recompute the drawn track, stays, legs and log from this._rows.
  _rebuild() {
    const c = this._c;
    const { filtered, drawn: pts } = cleanTrack(this._rows, c);
    this._filtered = filtered;
    this._lastDrawn = pts[pts.length - 1] || null;
    this._bounds = this._calcBounds(pts);

    // One path per calendar year so each year gets its own colour.
    const years = {};
    for (const p of pts) (years[p.t.getFullYear()] = years[p.t.getFullYear()] || []).push(p);
    const ys = Object.keys(years).sort();
    const firstYear = ys.length ? +ys[0] : 0;
    const colorOf = y => (c.year_colors && c.year_colors[y]) || PALETTE[(y - firstYear) % PALETTE.length];
    this._colorOf = colorOf;
    const paths = [];
    this._yearStats = [];
    const sailed = {};
    const f = this._filtered;
    for (let i = 1; i < f.length; i++) {
      const y = f[i].t.getFullYear();
      if ((f[i].t - f[i - 1].t) / 3600000 < MAX_GAP_HOURS) sailed[y] = (sailed[y] || 0) + distanceM(f[i - 1], f[i]) / 1852;
    }
    ys.forEach((y, i) => {
      const seg = years[y].slice();
      // Join each year to the previous one so the track has no gap at New Year.
      if (i > 0) { const prev = years[ys[i - 1]]; seg.unshift(prev[prev.length - 1]); }
      paths.push({ points: seg.map(p => ({ point: [p.lat, p.lon], timestamp: p.t })), color: colorOf(+y), name: `${c.title} ${y}`, fullDatetime: true });
      this._yearStats.push({ year: +y, nm: sailed[y] || 0, color: colorOf(+y) });
    });
    this._map.paths = paths;
    this._lastColor = paths.length ? paths[paths.length - 1].color : null;

    this._stopList = findStays(filtered, c);
    this._legs = computeLegs(filtered, this._stopList);
    this._totalNm = sailedNm(filtered);
    this._renderLegend(pts.length);
    this._afterEngine(() => { this._drawStops(); this._ensureLayers(); this._drawLiveTail(); });
    this._renderLog();
    if (c.geocode) this._geocodeMissing();
  }

  // History is stored about every 15 minutes, so the track would end short of the
  // boat marker. A separate two-point layer bridges the gap; it updates on every
  // position change without redrawing the whole track in ha-map.
  _livePos() {
    const s = this._c.entity && this._hass && this._hass.states[this._c.entity];
    const a = s && s.attributes;
    return a && typeof a.latitude === 'number' && typeof a.longitude === 'number' ? [a.latitude, a.longitude] : null;
  }

  _liveGeo() {
    const live = this._livePos();
    const last = this._lastDrawn;
    const features = live && last
      ? [{ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [[last.lon, last.lat], [live[1], live[0]]] } }]
      : [];
    return { type: 'FeatureCollection', features };
  }

  _drawLiveTail() {
    const live = this._livePos();
    this._liveKey = live ? live.join(',') : null;
    const e = this._engine();
    const src = e && e.map.getSource('sk-live');
    if (!src) return;
    src.setData(this._liveGeo());
    if (this._lastColor) e.map.setPaintProperty('sk-live', 'line-color', this._lastColor);
  }

  _calcBounds(pts) {
    if (!pts.length) return null;
    let a = 90, b = 180, c = -90, d = -180;
    for (const p of pts) { a = Math.min(a, p.lat); b = Math.min(b, p.lon); c = Math.max(c, p.lat); d = Math.max(d, p.lon); }
    return [[a, b], [c, d]];
  }

  _fitTrip() {
    if (!this._bounds || !this._map) return;
    // ha-map caps the fit at `zoom`, which defaults to the initial (overview) zoom.
    try { this._map.fitBounds(this._bounds, { pad: 0.05, zoom: 18 }); } catch (e) { /* map not ready yet */ }
  }

  _fitPts(pts) {
    const b = this._calcBounds(pts);
    if (!b) return;
    if (b[0][0] === b[1][0] && b[0][1] === b[1][1]) { this._map.setView([b[0][0], b[0][1]], 14); return; }
    const e = this._engine();
    if (e && this._logOpen) {
      // Keep the leg clear of the open log panel and the chip bar.
      const right = this._log.getBoundingClientRect().width + 36;
      e.map.fitBounds([[b[0][1], b[0][0]], [b[1][1], b[1][0]]], { padding: { top: 64, bottom: 56, left: 48, right }, maxZoom: 15 });
      return;
    }
    try { this._map.fitBounds(b, { pad: 0.1, zoom: 15 }); } catch (err) { /* map not ready yet */ }
  }

  // ---------- Stay names (configured, or Nominatim when geocode is on; cached per browser) ----------
  // Key format: "54.330,10.172" (lat,lon rounded to 3 decimals, about 100 m).
  _key(s) { return s.lat.toFixed(3) + ',' + s.lon.toFixed(3); }
  _loadNameCache() {
    let cached = {};
    try { cached = JSON.parse(localStorage.getItem(NAME_CACHE_KEY) || '{}'); } catch (e) { /* corrupt cache: start empty */ }
    return Object.assign(cached, this._c.stop_names || {});
  }
  _saveNameCache() {
    try {
      const fixed = this._c.stop_names || {};
      const own = {};
      for (const k of Object.keys(this._names)) if (!(k in fixed)) own[k] = this._names[k];
      localStorage.setItem(NAME_CACHE_KEY, JSON.stringify(own));
    } catch (e) { /* storage full or disabled: names are refetched next time */ }
  }
  _nameOf(s) { return (s && this._names[this._key(s)]) || ''; }
  // Example: {lat: 18.31288, lon: -64.8323} -> "18.313°N 64.832°W"
  _coordText(s) {
    return `${Math.abs(s.lat).toFixed(3)}°${s.lat >= 0 ? 'N' : 'S'} ${Math.abs(s.lon).toFixed(3)}°${s.lon >= 0 ? 'E' : 'W'}`;
  }
  _stayLabel(s) { return this._nameOf(s) || this._coordText(s); }
  async _geocodeMissing() {
    if (this._geoBusy) return;
    this._geoBusy = true;
    try {
      for (const s of this._stopList || []) {
        const k = this._key(s);
        if (k in this._names) continue;
        try {
          const lang = encodeURIComponent(this._lang() || 'en');
          const n = await fetch(`https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=${s.lat}&lon=${s.lon}&zoom=14&accept-language=${lang}`).then(r => r.json());
          const a = n.address || {};
          const place = a.village || a.town || a.city || a.hamlet || a.suburb || a.island || a.municipality || a.county || a.state || n.name || '';
          this._names[k] = place && place !== a.country ? [place, a.country || ''].filter(Boolean).join(', ') : (a.country ? 'off ' + a.country : 'at sea');
          this._saveNameCache();
        } catch (e) { break; }
        // Nominatim usage policy: at most one request per second.
        await new Promise(r => setTimeout(r, 1200));
      }
    } finally { this._geoBusy = false; }
    this._drawStops();
    this._renderLog();
  }

  // ---------- MapLibre access (ha-map internals) ----------
  _engine() {
    const e = this._map && this._map._engine;
    return e && e._maplibre && e._map ? { ml: e._maplibre, map: e._map } : null;
  }
  _afterEngine(fn, tries = 0) {
    const e = this._engine();
    if (e && e.map.isStyleLoaded && e.map.isStyleLoaded()) {
      // ha-map builds a new map on reconnect or engine fallback; bind to each one.
      if (this._styleHooked !== e.map) {
        this._styleHooked = e.map;
        // A theme switch replaces the style and drops custom layers; re-add them.
        e.map.on('styledata', () => setTimeout(() => this._ensureLayers(), 50));
        // Stays sit on the track, so a stay click must not also open the leg popup.
        e.map.on('click', 'sk-stays', ev => this._stayPopup(ev));
        e.map.on('click', 'sk-legs-hit', ev => { if (!ev.originalEvent._skHandled) this._legPopup(ev); });
        e.map.on('mouseenter', 'sk-stays', () => { e.map.getCanvas().style.cursor = 'pointer'; });
        e.map.on('mouseleave', 'sk-stays', () => { e.map.getCanvas().style.cursor = ''; });
        e.map.on('mouseenter', 'sk-legs-hit', () => { e.map.getCanvas().style.cursor = 'pointer'; });
        e.map.on('mouseleave', 'sk-legs-hit', () => { e.map.getCanvas().style.cursor = ''; });
      }
      fn(e);
    } else if (tries < 40) setTimeout(() => this._afterEngine(fn, tries + 1), 500);
  }

  _ensureLayers() {
    const e = this._engine();
    if (!e || !e.map.isStyleLoaded()) return;
    const map = e.map;
    if (this._seaOn && !map.getSource('sk-seamark')) {
      map.addSource('sk-seamark', { type: 'raster', tiles: ['https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png'], tileSize: 256, maxzoom: 18, attribution: '© OpenSeaMap' });
      map.addLayer({ id: 'sk-seamark', type: 'raster', source: 'sk-seamark', minzoom: 8 });
    } else if (!this._seaOn && map.getSource('sk-seamark')) {
      map.removeLayer('sk-seamark');
      map.removeSource('sk-seamark');
    }
    // Legs: an invisible wide line as tap target plus a highlight layer for the selection.
    const legGeo = {
      type: 'FeatureCollection',
      features: (this._legs || []).map((l, i) => ({ type: 'Feature', properties: { i }, geometry: { type: 'LineString', coordinates: l.pts.map(p => [p.lon, p.lat]) } })),
    };
    if (!map.getSource('sk-legs')) {
      map.addSource('sk-legs', { type: 'geojson', data: legGeo });
      map.addLayer({ id: 'sk-legs-hit', type: 'line', source: 'sk-legs', paint: { 'line-width': 16, 'line-opacity': 0.01, 'line-color': '#000' } });
      map.addLayer({ id: 'sk-legs-sel', type: 'line', source: 'sk-legs', filter: ['==', ['get', 'i'], this._selLeg ?? -1], paint: { 'line-width': 6, 'line-color': '#ffeb3b', 'line-opacity': 0.9 } });
    } else map.getSource('sk-legs').setData(legGeo);
    if (!map.getSource('sk-live')) {
      map.addSource('sk-live', { type: 'geojson', data: this._liveGeo() });
      map.addLayer({ id: 'sk-live', type: 'line', source: 'sk-live', layout: { 'line-cap': 'round' }, paint: { 'line-color': this._lastColor || '#e53935', 'line-width': 4 } });
    }
    const sg = this._stayGeo();
    if (!map.getSource('sk-stays')) {
      map.addSource('sk-stays', { type: 'geojson', data: sg });
      map.addLayer({
        id: 'sk-stays', type: 'circle', source: 'sk-stays',
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 2, 2.5, 8, 4.5, 13, 7],
          'circle-color': '#ffffff',
          'circle-stroke-color': '#1565c0',
          'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 2, 1, 10, 2.5],
        },
      });
    } else map.getSource('sk-stays').setData(sg);
    const ag = this._anchorGeo || { type: 'FeatureCollection', features: [] };
    if (!map.getSource('sk-anchor')) {
      map.addSource('sk-anchor', { type: 'geojson', data: ag });
      map.addLayer({ id: 'sk-anchor-fill', type: 'fill', source: 'sk-anchor', filter: ['==', ['get', 'k'], 'max'], paint: { 'fill-color': '#e53935', 'fill-opacity': 0.08 } });
      map.addLayer({ id: 'sk-anchor-max', type: 'line', source: 'sk-anchor', filter: ['==', ['get', 'k'], 'max'], paint: { 'line-color': '#e53935', 'line-width': 2 } });
      map.addLayer({ id: 'sk-anchor-warn', type: 'line', source: 'sk-anchor', filter: ['==', ['get', 'k'], 'warn'], paint: { 'line-color': '#fb8c00', 'line-width': 1.5, 'line-dasharray': [3, 2] } });
      map.addLayer({ id: 'sk-anchor-pt', type: 'circle', source: 'sk-anchor', filter: ['==', ['get', 'k'], 'pt'], paint: { 'circle-radius': 5, 'circle-color': '#e53935', 'circle-stroke-color': '#fff', 'circle-stroke-width': 2 } });
    } else map.getSource('sk-anchor').setData(ag);
  }

  // ---------- Stay markers ----------
  // Stays are a circle layer rather than DOM markers: a long voyage has hundreds,
  // and a layer stays light and shrinks to dots when zoomed out.
  _stayGeo() {
    return {
      type: 'FeatureCollection',
      features: (this._stopList || []).map((st, i) => ({ type: 'Feature', properties: { i }, geometry: { type: 'Point', coordinates: [st.lon, st.lat] } })),
    };
  }

  _drawStops() {
    const e = this._engine();
    const src = e && e.map.getSource('sk-stays');
    if (src) src.setData(this._stayGeo());
  }

  _stayPopup(ev) {
    const e = this._engine();
    const f = ev.features && ev.features[0];
    const st = f && this._stopList[f.properties.i];
    if (!e || !st) return;
    ev.originalEvent._skHandled = true;
    const name = this._stayLabel(st);
    new e.ml.Popup({ offset: 8, closeButton: false }).setLngLat([st.lon, st.lat])
      .setHTML(`<div style="color:#222;font-size:12px"><b>${this._esc(name)}</b><br>${this._fmtDate(st.from)} - ${this._fmtDate(st.to)}<br>${this._dur(st.to - st.from)}</div>`)
      .addTo(e.map);
  }

  // ---------- Legs ----------
  _legText(l) {
    const fromN = this._stayLabel(l.from);
    const toN = l.to ? this._stayLabel(l.to) : 'underway';
    const start = this._fmtDate(l.start), end = this._fmtDate(l.end);
    return {
      title: `${fromN} → ${toN}`,
      date: start === end ? start : `${start} - ${end}`,
      stats: `${l.nm.toFixed(1)} nm · ${this._durH(l.hours)} · avg ${l.kn.toFixed(1)} kn`,
    };
  }
  _selectLeg(i) {
    this._selLeg = i;
    if (this._log) this._log.querySelectorAll('.sktc-leg').forEach(row => row.classList.toggle('sel', +row.dataset.i === i));
    const e = this._engine();
    if (e && e.map.getLayer('sk-legs-sel')) e.map.setFilter('sk-legs-sel', ['==', ['get', 'i'], i]);
  }
  _legPopup(ev) {
    const e = this._engine();
    const f = ev.features && ev.features[0];
    if (!e || !f) return;
    const i = f.properties.i, l = this._legs[i];
    if (!l) return;
    const t = this._legText(l);
    this._selectLeg(i);
    new e.ml.Popup({ closeButton: false }).setLngLat(ev.lngLat)
      .setHTML(`<div style="color:#222;font-size:12px"><b>${this._esc(t.title)}</b><br>${t.date}<br>${t.stats}</div>`)
      .addTo(e.map);
  }
  _renderLog() {
    if (!this._log) return;
    this._log.hidden = !this._logOpen;
    if (!this._logOpen) { this._selectLeg(-1); return; }
    const legs = this._legs || [];
    const total = legs.reduce((sum, l) => sum + l.nm, 0);
    let body = '';
    let lastYear = null;
    for (let i = legs.length - 1; i >= 0; i--) {
      const l = legs[i], t = this._legText(l), y = l.start.getFullYear();
      if (y !== lastYear) {
        const yearLegs = legs.filter(x => x.start.getFullYear() === y);
        const nm = yearLegs.reduce((sum, x) => sum + x.nm, 0);
        const color = this._colorOf ? this._colorOf(y) : 'var(--divider-color)';
        body += `<div class="sktc-year" style="border-left-color:${this._esc(color)}"><span>${y}</span><span class="sktc-muted">${yearLegs.length} legs · ${nm.toFixed(0)} nm</span></div>`;
        lastYear = y;
      }
      body += `<div class="sktc-leg${i === this._selLeg ? ' sel' : ''}" data-i="${i}" tabindex="0">`
        + `<div class="sktc-leg-title">${this._esc(t.title)}</div>`
        + `<div class="sktc-leg-meta">${t.date} · ${t.stats}</div></div>`;
    }
    if (!legs.length) body = '<div class="sktc-empty">No legs yet. A leg starts when the boat leaves a stay.</div>';
    this._log.innerHTML = `<div class="sktc-log-head"><div class="sktc-log-title">Log<div>${legs.length} legs · ${total.toFixed(0)} nm</div></div>`
      + '<button class="sktc-icon-btn" title="Close"><ha-icon icon="mdi:close"></ha-icon></button></div>'
      + `<div class="sktc-log-body">${body}</div>`;
    this._log.querySelector('.sktc-icon-btn').addEventListener('click', () => this._toggleLog());
    this._log.querySelectorAll('.sktc-leg').forEach(row => {
      const pick = () => { const i = +row.dataset.i; this._selectLeg(i); this._fitPts(legs[i].pts); };
      row.addEventListener('click', pick);
      row.addEventListener('keydown', ev => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); pick(); } });
    });
  }

  // ---------- Anchor alarm ----------
  async _loadAnchor() {
    const gen = this._gen;
    let a;
    try {
      a = await this._hass.callWS({ type: 'signalk_ha/anchor', ...this._target() });
    } catch (e) {
      return; // Signal K briefly unreachable: keep the last circle until the next poll.
    }
    if (gen !== this._gen) return;
    const pos = a.position && a.position.value;
    const max = a.maxRadius && a.maxRadius.value;
    const warn = a.warningRadius && a.warningRadius.value;
    const feats = [];
    if (pos && pos.latitude != null && max) {
      feats.push(this._circle(pos, max, 'max'));
      if (warn && warn < max) feats.push(this._circle(pos, warn, 'warn'));
      feats.push({ type: 'Feature', properties: { k: 'pt' }, geometry: { type: 'Point', coordinates: [pos.longitude, pos.latitude] } });
      this._anchorPos = pos;
    } else this._anchorPos = null;
    this._anchorGeo = { type: 'FeatureCollection', features: feats };
    this._btnAnchor.hidden = !this._anchorPos;
    this._btnAnchor.querySelector('.lbl').textContent = this._anchorPos ? `Anchor ${Math.round(max)} m` : 'Anchor';
    this._afterEngine(() => this._ensureLayers());
  }
  _circle(pos, r, k) {
    const pts = [], R = 6371000, lat = pos.latitude * Math.PI / 180;
    for (let i = 0; i <= 64; i++) {
      const b = (i / 64) * 2 * Math.PI;
      pts.push([pos.longitude + (r * Math.sin(b)) / (R * Math.cos(lat)) * 180 / Math.PI, pos.latitude + (r * Math.cos(b)) / R * 180 / Math.PI]);
    }
    return { type: 'Feature', properties: { k }, geometry: { type: 'Polygon', coordinates: [pts] } };
  }
  _fitBoat() {
    const live = this._livePos();
    if (live) this._map.setView(live, 14);
  }

  _fitAnchor() {
    if (!this._anchorPos) return;
    this._map.setView([this._anchorPos.latitude, this._anchorPos.longitude], 17);
  }

  _dur(ms) { return this._durH(ms / 3600000); }
  _durH(h) {
    if (h < 1) return `${Math.round(h * 60)} min`;
    if (h < 48) return `${h.toFixed(h < 10 ? 1 : 0)} h`;
    return `${(h / 24).toFixed(0)} days`;
  }
}

if (!customElements.get('signalk-track-card')) {
  customElements.define('signalk-track-card', SignalKTrackCard);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: 'signalk-track-card', name: 'Signal K track', description: 'Voyage history from the Signal K History API' });
}
