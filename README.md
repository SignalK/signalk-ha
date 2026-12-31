# Signal K (signalk_ha)

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg?color=%2318BCF2)](https://github.com/hacs/integration)
![GitHub Release](https://img.shields.io/github/v/release/SignalK/signalk-ha?include_prereleases&sort=semver&color=%2318BCF2&link=https%3A%2F%2Fgithub.com%2FSignalK%2Fsignalk-ha%2Freleases)

[Signal K](https://signalk.org) is an open marine data platform and standard. This integration connects it to Home Assistant, turning vessel data into native entities and automation‑ready notification events. It discovers data via REST, then updates entities via the Signal K WebSocket delta stream. Multiple instances are supported: each config entry represents one Signal K server and one vessel device.

## Installation

### HACS

To add the Signal K integration to your Home Assistant instance, use this My button:  
  
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=SignalK&repository=signalk-ha&category=integration)

Ensure you have [HACS installed](https://www.hacs.xyz/docs/use/configuration/basic/) in your Home Assistant instance before clicking the button.

### Manual installation

If you prefer to install manually:

1. Download the latest release ZIP from `https://github.com/SignalK/signalk-ha/releases`.
2. Extract the ZIP and copy `custom_components/signalk_ha` into your Home Assistant `config/custom_components` directory.
3. Restart Home Assistant.

## Configuration

1. Open Settings > Devices & Services > Add Integration > Signal K.
   - If Signal K is discovered via mDNS/zeroconf, Home Assistant will offer a pre-filled setup flow (`_signalk-http` and `_signalk-https`).
2. Enter parameters (see Setup parameters below).
3. Enable notifications and configure notification paths used for Event entities.
4. If the Signal K server requires authentication, Home Assistant creates an access request. Approve it in the Signal K admin UI (Security > Access Requests); Home Assistant continues automatically after approval.
5. The integration fetches vessel data and creates entities. If it finds `navigation.position`, it enables the vessel's GPS tracker by default.
6. Enable the entities you want in the entity registry and wait for updates.

### Setup parameters

| Parameter | Description | Default |
| --- | --- | --- |
| Host | Hostname or URL (http/https). If you include a scheme, TLS and port are inferred. | Required |
| Port | Signal K port. | 3000 |
| Use TLS (https/wss) | Enable if your Signal K uses HTTPS/WSS. | Off |
| Ignore certificate errors | Allow self-signed certificates. | Off |
| Entity ID prefix | Optional prefix added to all entity IDs (e.g. `boat` produces `sensor.boat_sog`). Leave empty for default naming. | Empty |

### Options

| Option | Description | Default |
| --- | --- | --- |
| Data groups to include | Which Signal K groups are discovered (navigation, environment, tanks, etc.). | Navigation, Environment, Tanks |
| Discovery refresh interval (hours) | How often REST discovery refreshes entity metadata. | 24 |
| Enable notifications | Subscribe to all `notifications.*` updates and publish them on the HA event bus. | On |
| Notification paths | Paths to create event entities for (one per line, empty to disable). Use `notifications.*` to expose all. | `notifications.*` |
| Notification prefixes to ignore | Notification path prefixes that get no event entity (one per line). | `notifications.security.` |
| Default subscription period (ms) | Default Signal K subscription keepalive period for discovered sensor paths. | 5000 |
| Default minimum update interval (seconds) | Default minimum time between Home Assistant state writes for sensors. | 5.0 |
| Path policy overrides | Optional per-path overrides, one per line: `path, period_ms=..., min_update_seconds=..., tolerance=...`. | Empty |

## How it works

Signal K is broad and high‑rate, so the integration intentionally separates discovery from live updates. It discovers the full data model, creates entities, and then subscribes only to the enabled entity paths. This limits data churn in Home Assistant and keeps CPU usage low.

### Discovery

Discovery starts with mDNS/zeroconf (HTTP/HTTPS records only), then uses the Signal K server discovery document (`GET /signalk`) to resolve the REST and WebSocket endpoints, and finally fetches `/signalk/v1/api/vessels/self` to build the entity catalog for the selected data groups.
REST discovery runs on startup and every 24 hours (configurable in Options); missing paths are marked unavailable with `last_seen`, and entities are never deleted automatically.
Discovery is idempotent: re-runs can add new entities or refresh metadata without breaking existing entity IDs.

### Entity creation

Discovered data sensors and the `geo_location` entity start disabled. The own-vessel GPS tracker and several [diagnostic sensors](#diagnostic-sensors) start enabled.
For each path, the integration first consults the Signal K schema metadata, then merges in vessel‑specific metadata from `/vessels/self`. The entity attribute `spec_known` indicates whether the path exists in the Signal K specification.
Units and icons are suggested when metadata is available, and names are made human‑readable; if duplicates exist, names are disambiguated using their path context (e.g., “Navigation Speed Over Ground” vs “Wind Speed Over Ground”).

### Vessel position (device tracker)

When `navigation.position` is discovered, the integration creates one GPS `device_tracker` for the vessel. Use it on the Home Assistant map or in zone automations. The existing `geo_location` entity remains available for the Signal K track card and keeps its original update cadence.

Use `last_fix_at` rather than Home Assistant's `last_updated` to check GPS freshness. It reports the UTC timestamp from the Signal K position delta, never the time Home Assistant received or wrote it. The tracker omits `last_fix_at` if the timestamp is missing, invalid, or more than 60 seconds ahead of Home Assistant's clock; the log shows a warning for timestamps ahead of the clock. A replayed position does not replace a newer one. If no newer fix arrives and a source with older timestamps keeps advancing for 30 seconds, for example after its clock was corrected or when it takes over from another receiver, the tracker follows that source. To investigate a missing or old fix time, compare `last_fix_by_path` with `last_update_by_path` in the integration's diagnostics.

New fixes are written even when the vessel is stationary, with a five-second minimum interval by default. To change it, use the `min_update_seconds` override for `navigation.position`. Movement tolerance does not apply to the tracker, and GPS accuracy uses Home Assistant's default.

### Subscriptions

WebSocket subscriptions use the discovered stream endpoint and resubscribe after reconnects.
Only enabled entity paths are subscribed using `format=delta` and `policy=ideal`. If notifications are enabled, the integration also subscribes to `notifications.*` so alerts stay reliable.
Per‑path periods are applied when available so high‑rate signals don’t overwhelm Home Assistant.

### Updates

Incoming deltas update an internal cache and are throttled before writing state to Home Assistant, reducing recorder and UI load.
The churn‑reduction pipeline has multiple layers that work together:

- Server-side throttling: subscriptions send `minPeriod` (max rate) and `period` (keepalive) so the Signal K server reduces bursts before HA sees them.
- Coordinator coalescing: updates are buffered for a short window so many deltas collapse into a single HA state update.
- Entity throttling: most entities enforce a minimum update interval plus a per‑path tolerance so tiny value changes do not trigger writes. The GPS tracker uses the interval but writes on a new fix regardless of movement.
- Staleness: if updates stop, entities are marked unavailable after `stale_seconds`.

The `last_seen` attribute, and `last_fix_at` on the vessel tracker, are live only: they are available to dashboards, templates and automations, but they are left out of the recorder because they change with every update and would grow the database.

The global defaults for subscription period and minimum update interval are set in Options. Individual paths can be tuned further with per‑path policy overrides (see below).

### Path policy tuning

You can tune update behavior for all sensors globally, or override individual paths:

- **Global defaults**: set `Default subscription period (ms)` and `Default minimum update interval (seconds)` in integration options. These apply to every sensor that has no explicit override.
- **Per-path overrides**: add lines to `Path policy overrides` in options, one path per line.

Each override line has the form:

```text
path, period_ms=<ms>, min_update_seconds=<s>, tolerance=<value>
```

All three fields are optional. Omitted fields inherit the configured global defaults, not the hard-coded constants. `tolerance` is the minimum absolute change required to trigger a state write; it must be zero or positive (0 disables the filter).

Example:

```text
environment.wind.speedTrue, period_ms=1000, min_update_seconds=1.0, tolerance=0.2
navigation.speedOverGround, period_ms=2000
navigation.headingTrue, tolerance=0.5
```

### Tuning path policies via service

You can also set or update a single path policy from Developer Tools without editing the options text manually. The service persists the change to options and reloads the integration automatically. Both actions are limited to administrators. Automations and scripts that run without a user are not affected.

Open Developer Tools > Actions, select `signalk_ha.set_path_policy`, and fill in the fields:

| Field | Required | Description |
| --- | --- | --- |
| `entry_id` | Yes | Signal K config entry ID (visible in Settings > Devices & Services > Integration info). |
| `path` | Yes | Canonical Signal K path to tune. |
| `period_ms` | No | Subscription keepalive period in milliseconds (minimum `1000`). |
| `min_update_seconds` | No | Minimum time between HA state writes in seconds (minimum `0.5`). |
| `tolerance` | No | Minimum absolute value change to trigger a write (minimum `0`). |

For example, to reduce how often a noisy true-wind sensor writes to the recorder:

```yaml
action: signalk_ha.set_path_policy
data:
  entry_id: 01J6QYV9S5W30A6C5MK8M6Y1DP
  path: environment.wind.speedTrue
  period_ms: 1000
  min_update_seconds: 1.0
  tolerance: 0.2
```

To remove an override and fall back to the global defaults, use `signalk_ha.clear_path_policy`:

```yaml
action: signalk_ha.clear_path_policy
data:
  entry_id: 01J6QYV9S5W30A6C5MK8M6Y1DP
  path: environment.wind.speedTrue
```

### Notifications

When notifications are enabled, Signal K notifications (`notifications.*`) are forwarded as Home Assistant events. The event type is `signalk_<vesselname>_notification`. Notifications are also exposed as Event entities (domain `event`) so you can build automations in the UI. The Notification Paths option controls which Event entities are created.

The Home Assistant event payload includes:

- Event: `signalk_<vesselname>_notification` (example: `signalk_ona_notification`)
- Payload includes: `path`, `value`, `state`, `message`, `method`, `timestamp`, `source`, `vessel_id`, `vessel_name`, `entry_id`

The following automation creates a persistent notification in Home Assistant when an anchor alarm is raised:

```yaml
alias: Signal K Anchor Alarm
description: ""
mode: single
triggers:
  - event_type: signalk_ona_notification
    event_data:
      path: notifications.navigation.anchor
    trigger: event
conditions:
  - condition: template
    value_template: |
      {{ trigger.event.data.state in ['warn', 'alarm', 'emergency'] }}
actions:
  - action: persistent_notification.create
    metadata: {}
    data:
      message: "{{ trigger.event.data.message }}"
```

### Diagnostic sensors

Diagnostic sensors summarize connection health and message flow.

| Sensor | Description | Default |
| --- | --- | --- |
| Connection State | WebSocket connection state (`connected`, `connecting`, `reconnecting`, `disconnected`). | On |
| Last Error | Last recorded connection or parsing error (if any). | On |
| Reconnect Count | Number of reconnects since startup. | On |
| Last Message | Timestamp of the last received WebSocket message. | Off |
| Notification Count | Number of notifications received since startup. | On |
| Last Notification | Timestamp and attributes for the last notification event. | On |
| Message Count | Total messages received since startup. | Off |
| Messages per Hour | Average messages per hour since the first message. | Off |
| Notifications per Hour | Average notifications per hour since the first notification. | Off |

## Track card

The integration ships a Lovelace card that draws the vessel's voyage on the Home Assistant map. It needs a Signal K History API provider such as the signalk-parquet plugin; the Home Assistant recorder only keeps about 10 days. The card loads automatically, so no dashboard resource needs to be added.

```yaml
type: custom:signalk-track-card
entity: geo_location.ona_position
```

The whole voyage is loaded once; every `refresh_minutes` the card fetches only the newest positions. The track is extended to the live position of `entity`, so it ends at the boat marker. Stays without a name show their coordinates. The control bar zooms to the whole voyage or the boat, toggles seamarks, and opens the log of legs; selecting a leg highlights and zooms to it.

| Option | Description | Default |
| --- | --- | --- |
| `entity` | Position entity shown as live marker; also selects the Signal K server. | none |
| `entry_id` | Config entry to read from when no `entity` is given and several servers are set up. | only entry |
| `from` | Start of the voyage (ISO 8601). | all recorded history |
| `resolution` | Seconds per history sample. signalk-parquet records position about every 15 minutes, so finer values add little. | `900` |
| `refresh_minutes` | How often newer positions are fetched. | `15` |
| `min_move_m` | Drop points closer than this to the previous drawn point. | `100` |
| `max_speed_kn` | Drop single positions implying a faster speed (GPS jumps). | `30` |
| `stop_hours`, `stop_radius_m` | A stay is at least `stop_hours` within `stop_radius_m`. | `3`, `250` |
| `year_colors` | Track colour per year, e.g. `{2024: '#e53935'}`. | palette |
| `seamarks` | Show the OpenSeaMap seamark overlay. | `true` |
| `anchor` | Draw the anchor alarm circle from `navigation.anchor`. | `true` |
| `anchor_refresh_seconds` | Anchor alarm poll interval while an alarm is armed. Without one the card checks every 5 minutes. | `30` |
| `geocode` | Name stays via OpenStreetMap Nominatim. Sends stay coordinates to nominatim.openstreetmap.org; names are cached in the browser. | `false` |
| `stop_names` | Fixed stay names keyed by `lat,lon` rounded to 3 decimals, e.g. `{"54.330,10.172": "Kiel"}`. | `{}` |
| `fit` | Initial view: `trip` (whole voyage) or `position`. | `trip` |
| `title` | Track name shown in map tooltips. | `Voyage` |

If no history provider is installed, the card shows a notice instead of the track. History responses are capped at 32 MB; a larger request is refused with a notice to narrow `from` or raise `resolution`.

## Privacy

- Contact details the Signal K server may hold (`communication.phoneNumber`, `satPhoneNumber`, `email`...) never become entities and are not served through the history command, because entity states are recorded and visible to every Home Assistant user.
- Diagnostics are safe to attach to an issue: server addresses, the vessel id (MMSI), the vessel name and the content of the last notification are redacted, as are the ids of other vessels.

## Troubleshooting

- Verify the REST URL is reachable in a browser or `curl`.
- If you use a self-signed certificate, enable "Ignore certificate errors".
- If authentication is required, approve the access request in Signal K and wait for Home Assistant to continue automatically.
- If approval times out, reopen the config flow to retry the access request.
- Use the Diagnostics panel for connection state, counters, and last update timestamps.
- Reload the integration after connection settings change.

### Docker networking and `.local` hostnames

If Home Assistant runs in Docker (bridge mode) and the Signal K server is on a `.local` (mDNS) name, Home Assistant typically cannot resolve that name even when the host can. Symptoms: the config flow reports that the host could not be resolved, while `curl` from the host works.

You can connect by entering the server's LAN IP address. When the address you enter does not match what the Signal K discovery document reports (which is common, since SK servers usually advertise their hostname), the config flow shows an extra step asking which address to use. Choose "Use the address I entered" so Home Assistant keeps using the IP for both REST and WebSocket, bypassing mDNS entirely.

Alternative fixes:

1. Run Home Assistant with `--network=host` (compose: `network_mode: host`) so it shares the host's network namespace.
2. Place both containers on the same user-defined Docker network and address Signal K by container name.

## Removal

1. Disable the integration in Home Assistant.
2. Remove the config entry from the Integrations UI.
3. Revoke the Home Assistant access in the Signal K admin UI (Security > Devices > look for `signalk_ha`).
4. (Optional) Delete any entities you no longer want in the entity registry.
