# Changelog

## Unreleased

### Breaking Changes

- `environment.outside.humidity` reports `%` (0-100) instead of the raw Signal K `ratio` (0-1), as `environment.outside.relativeHumidity` already does. Automations, templates and dashboards that use the ratio need updating, and so does a path policy tolerance set for this path, which now counts in percentage points.
- Battery `capacity.stateOfCharge` and `capacity.stateOfHealth` report `%` (0-100) instead of the raw Signal K `ratio` (0-1). Automations, templates and dashboards that use the ratio need updating. Path policy `tolerance` overrides for these paths now apply to the percent value: multiply them by 100 (`0.02` becomes `2`).

### Bug Fixes

- Keep the `last_seen` attribute out of the recorder. It changed on every update, so each recorded state stored its own copy of all attributes and the database grew quickly. The attribute is still available on the live entities. Rows recorded earlier disappear with the normal recorder purge.
- Stop rounding most numeric sensors to whole numbers. A depth of 1.94 m was shown as 2 m and a temperature of 21.7 °C as 22 °C. Only the display was affected, not the recorded values. Angles, percentages, power and durations are still shown without decimals.
- Set device classes for depth (DBT, DBS, DBK and transducer to keel), water and outside temperature, outside pressure and outside humidity, so Home Assistant can convert depth, temperature and pressure. With US units, new entities show ft, °F and inHg. Existing entities, including ones that are still disabled, keep their unit; change it in the entity settings. These sensors now use Home Assistant's icon for their device class.
- Record long-term statistics for outside humidity.
- Give battery state of charge the `battery` device class, and record long-term statistics for state of charge and state of health. Both are shown with one decimal.
- Set device classes for battery temperature and time remaining, so Home Assistant can convert them. With US units, new battery temperature entities show °F. Time remaining stays in seconds until another unit, such as hours, is chosen in the entity settings.
- Stop using the `async_timeout` package, which the integration did not declare and recent Home Assistant versions no longer install themselves. Without it the integration could not be loaded.
- Update depth (DBT, DBS, DBK) when it changes by 0.1 m, no longer only after more than 0.5 m. Smaller changes could stay hidden for up to 5 minutes. This records more states; set a path policy `tolerance` to change it.
- Keep the display precision of sensors when Home Assistant starts while the Signal K server is unreachable, and set it for sensors that have no value yet when they are discovered. Values such as 56.99999999999999 were shown until the integration was reloaded.
- Set device classes for temperature, dew point, heat index, pressure and relative humidity below `environment.inside`, with or without a zone, and for `environment.depth.surfaceToTransducer`, so Home Assistant can convert them. As above, existing entities keep their unit.
- Record long-term statistics for inside relative humidity.
- Set the temperature device class for all other temperatures converted from Kelvin too, such as engines, tanks, chargers, outside dew point and wind chill, so Home Assistant can convert them. As above, existing entities keep their unit and use Home Assistant's icon.
- Show the correct value for sensors that the server sends in `°F` when Home Assistant starts while it is unreachable. They were converted as if they were angles.

## 4.0.0

### Breaking Changes

- `signalk_ha.set_path_policy` and `signalk_ha.clear_path_policy` are limited to administrators. Both change the integration options and reload the entry, which any signed-in user could do before. Automations and scripts that run without a user are not affected.
- Sensors for `communication.phoneNumber`, `communication.satPhoneNumber`, `communication.email`, `communication.emailHf`, `communication.skipperName` and `communication.crewNames` are no longer created, and existing ones are removed on upgrade. Their states were recorded and visible to every Home Assistant user. Values already recorded stay until the recorder purges them; run the `recorder.purge_entities` action for those entity ids to remove them sooner. The history websocket command refuses these paths as well. Call signs are still available.

### Bug Fixes

- Diagnostics no longer identify the vessel. The vessel id (usually the MMSI), the vessel name and the value and message of the last notification are redacted, along with the ids of other vessels in its path, and server addresses are removed from the error texts.
- Notification paths, ignored notification prefixes and path policy overrides are multi-line fields in the setup and options dialogs. They were single-line inputs: a second line could not be entered, and saving a value with several lines could run them together.
- Emptying one of these fields saves it empty. The previous value came back before, so event entities could not be switched off by clearing the notification paths, and the last path policy could not be removed in the options.

## 3.0.1

### Bug Fixes

- Point the documentation, issue tracker and HACS install links to `SignalK/signalk-ha`, where the repository now lives.
- Remove the oversized brand logo that hassfest warned about. Home Assistant shows the identical icon instead.

## 3.0.0

### Breaking Changes

- Angle sensors report plain `°`. The `° T`, `° M` and `° C` suffixes are gone; the entity name (HDT, HDM, COG Magnetic, Heading Compass) still says which reference an angle uses. Dashboards and automations that compare the unit string need updating.
- Long-term statistics of HDT, HDM, COG, COG Magnetic, AWA, TWA and TWA Ground recorded by earlier releases are cleared once on upgrade. They were arithmetic means, which are wrong for a value that wraps at 360°, and Home Assistant refuses to continue them under the new state class.

### Bug Fixes

- Record headings, courses and wind angles with `MEASUREMENT_ANGLE`, so long-term statistics use a circular mean. A boat steering 355-005° averaged to about 180°, and a run dead downwind (AWA ±180°) averaged to head to wind. Wind direction (GWD) now produces long-term statistics as well.

## 2.3.0

### Features

- Add a bundled `custom:signalk-track-card` that draws the voyage from the Signal K History API (e.g. signalk-parquet) on the map, with per-year colours, stay detection, a leg log, OpenSeaMap seamarks and the anchor alarm circle. The card is served by the integration, so no Lovelace resource is needed. It loads the whole recorded history once and then fetches only new positions, and extends the track to the live boat position.
- Add `signalk_ha/history/values` and `signalk_ha/anchor` websocket commands that proxy Signal K through the integration's connection and access token.

### Bug Fixes

- Path policies now apply to `navigation.position`. The position entity kept module defaults for its subscription period, minimum update interval and tolerance, so a policy set for that path was accepted and then ignored.
- Pass the config entry to the data update coordinators explicitly. Home Assistant deprecated the implicit lookup and raises outside a setup context.

## 2.2.0

### Bug Fixes

- Use canonical Home Assistant unit constants so converted sensors report standard units (temperature now shows `°C` instead of `degC`).
- Save per-path policy changes made with `set_path_policy` when the path already has an override; the update could previously be silently dropped.
- Report every Kelvin path in Celsius. Derived temperatures (`dewPoint`, `heatIndexTemperature`, `regulatorTemperature`, `panelTemperature`, engine `coolantTemperature` and the temperature thresholds) were left in Kelvin next to siblings in Celsius.
- Convert values correctly for sensors restored from the entity registry when the Signal K schema does not describe the path. `propulsion.port.temperature` could report the raw Kelvin value under a Celsius label after a restart where the server was unreachable.

### Features

- Expose `navigation.log` and `navigation.trip.log` as cumulative distance sensors converted to nautical miles (`nmi`).
- Derive `state_class` from the reported unit for paths with no explicit mapping, so they start producing long-term statistics. Limited to units that will not change later (`°C`, `hPa`, `V`, `A`, `W`, `Hz`), and never for configuration paths such as setpoints and thresholds.

## 2.1.0

### Features

- Add configurable default subscription period and minimum update interval in integration options.
- Add per-path policy overrides in options for `period_ms`, `min_update_seconds`, and `tolerance`.
- Add `signalk_ha.set_path_policy` service with full schema and Developer Tools guidance.
- Add `signalk_ha.clear_path_policy` service to remove a per-path override.

## 2.0.0

### Breaking Changes

- Improved marine naming conventions and angle unit handling may rename existing entities. Review your entity IDs and automations after upgrading.

### Features

- Add optional entity ID prefix in config flow to namespace entity IDs (e.g. `boat` produces `sensor.boat_sog`).
- Default display precision for angle and speed sensors.
- Improved marine naming with proper nautical abbreviations (HDG, HDM, COG, SOG, etc.).

### Bug Fixes

- Classify angle units with schema-aware true/magnetic/compass rules.
- Preserve default entity IDs when the prefix is left empty.

## 1.2.0

### Improvements

- Add possibility to ignore specific event entities from being created.
- Reduce data churn by improving tolerance values and calculations.

### Bugfixes

- Handle case when a access request is denied.

### Miscellaneous

## 1.1.0

### Improvements

- Reduce data churn by improving tolerance values and calculations.
- Refresh doesn't only update entities but also device metadata (server version and user editable values).

### Bug Fixes

- Integration didn't handle certain edge cases after token refresh automatically.
- Already added devices were being displayed under "Discovered" in the UI.

### Miscellaneous

- Push test coverage to 100%.
- Add comments and documentation for clarity throughout the codebase.

## 1.0.0

- Initial public release.
