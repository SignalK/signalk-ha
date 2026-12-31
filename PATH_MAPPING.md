# PATH Mapping

This document captures current Signal K -> Home Assistant naming and unit mapping behavior for `signalk_ha`.

## Marine Convention References

- Signal K specification (path semantics and true/magnetic meanings): https://signalk.org/specification
- Public NMEA sentence reference (legacy and common abbreviations such as HDT/HDM/DBT/DBS/DBK): https://gpsd.gitlab.io/gpsd/NMEA.html

## Exact Path Mapping

| path | display name | unit | device class | conversion |
|---|---|---|---|---|
| `environment.depth.belowKeel` | `DBK` | `m` | `distance` | `` |
| `environment.depth.belowSurface` | `DBS` | `m` | `distance` | `` |
| `environment.depth.belowTransducer` | `DBT` | `m` | `distance` | `` |
| `environment.depth.surfaceToTransducer` | `` | `m` | `distance` | `` |
| `environment.depth.transducerToKeel` | `` | `m` | `distance` | `` |
| `environment.outside.humidity` | `` | `%` | `humidity` | `ratio_to_percent` |
| `environment.outside.pressure` | `` | `hPa` | `atmospheric_pressure` | `pa_to_hpa` |
| `environment.outside.relativeHumidity` | `` | `%` | `humidity` | `ratio_to_percent` |
| `environment.outside.temperature` | `` | `°C` | `temperature` | `k_to_c` |
| `environment.water.temperature` | `` | `°C` | `temperature` | `k_to_c` |
| `environment.wind.angleApparent` | `AWA` | `°` | `` | `rad_to_deg` |
| `environment.wind.angleTrueGround` | `TWA Ground` | `°` | `` | `rad_to_deg` |
| `environment.wind.angleTrueWater` | `TWA` | `°` | `` | `rad_to_deg` |
| `environment.wind.directionMagnetic` | `GWD Magnetic` | `°` | `` | `rad_to_deg` |
| `environment.wind.directionTrue` | `GWD` | `°` | `` | `rad_to_deg` |
| `environment.wind.speedApparent` | `AWS` | `kn` | `speed` | `ms_to_knots` |
| `environment.wind.speedOverGround` | `GWS` | `kn` | `speed` | `ms_to_knots` |
| `environment.wind.speedTrue` | `TWS` | `kn` | `speed` | `ms_to_knots` |
| `navigation.courseOverGroundMagnetic` | `COG Magnetic` | `°` | `` | `rad_to_deg` |
| `navigation.courseOverGroundTrue` | `COG` | `°` | `` | `rad_to_deg` |
| `navigation.headingMagnetic` | `HDM` | `°` | `` | `rad_to_deg` |
| `navigation.headingTrue` | `HDT` | `°` | `` | `rad_to_deg` |
| `navigation.speedOverGround` | `SOG` | `kn` | `speed` | `ms_to_knots` |
| `navigation.speedThroughWater` | `STW` | `kn` | `speed` | `ms_to_knots` |
| `tanks.freshWater.0.currentLevel` | `` | `%` | `` | `ratio_to_percent` |

An empty display name means the name comes from the Signal K metadata or the path. The unit
is what the integration reports; Home Assistant converts it for sensors with a convertible
device class, following the unit system for new entities and the entity settings afterwards.
`environment.depth.surfaceToTransducer` and `environment.depth.transducerToKeel` are fixed
offsets and have no state class.

## Pattern Path Mapping

`*` stands for one path segment, the instance id. The `environment.inside` rows also apply
without a zone, as in `environment.inside.temperature`.

| path | device class | unit | conversion |
|---|---|---|---|
| `electrical.batteries.*.capacity.stateOfCharge` | `battery` | `%` | `ratio_to_percent` |
| `electrical.batteries.*.capacity.stateOfHealth` | `` | `%` | `ratio_to_percent` |
| `electrical.batteries.*.capacity.timeRemaining` | `duration` | `s` | `` |
| `electrical.batteries.*.temperature` | `temperature` | `°C` | `k_to_c` |
| `environment.inside.*.dewPoint` | `temperature` | `°C` | `k_to_c` |
| `environment.inside.*.dewPointTemperature` | `temperature` | `°C` | `k_to_c` |
| `environment.inside.*.heatIndexTemperature` | `temperature` | `°C` | `k_to_c` |
| `environment.inside.*.pressure` | `atmospheric_pressure` | `hPa` | `pa_to_hpa` |
| `environment.inside.*.relativeHumidity` | `humidity` | `%` | `ratio_to_percent` |
| `environment.inside.*.temperature` | `temperature` | `°C` | `k_to_c` |

## Circular Angles

Headings, courses and wind angles wrap at 0/360°, so an arithmetic mean of 359° and 1°
is 180°, the opposite direction. HDT, HDM, COG, COG Magnetic, AWA, TWA, TWA Ground, GWD
and GWD Magnetic therefore use `MEASUREMENT_ANGLE`, which has Home Assistant record a
circular mean in long-term statistics.

Home Assistant only accepts a unit of exactly `°` for that state class, so angles carry
no true/magnetic/compass suffix. The entity name says which reference an angle uses.
Circular means are normalised to 0-360°, so a port-side AWA of -35° shows as 325° in
long-term statistics while the live state stays -35°.

Statistics recorded by earlier releases used an arithmetic mean under units such as
`° T`. Home Assistant will not continue them, so the integration clears those
statistics for the nine sensors above on setup; new ones start immediately.

Angles that never wrap (rudder angle, heel, leeway, magnetic variation) are not
mapped and keep no state class.

## Device Class for Unmapped Paths

Every path converted from Kelvin to `°C` gets the `temperature` device class, so Home
Assistant can convert it. Other unmapped paths get none: metres may be a depth or the
distance to a waypoint, and Home Assistant would pick an unsuitable unit for one of them.

## State Class for Unmapped Paths

Paths with no entry in the exact or pattern mapping get their `state_class` from the
unit they report. `MEASUREMENT` is applied when that unit is one of `°C`, `hPa`, `V`,
`A`, `W` or `Hz`, matched case-insensitively.

The check is on the reported unit, after conversion, not on `meta.units`. A Signal K
path the conversion does not catch keeps its raw unit and therefore stays out on its
own, with no list of conversion rules to keep in step.

The allowlist is narrower than the schema vocabulary on purpose:

| left out | why |
|---|---|
| `m`, `s`, `m/s`, `m3`, `ratio`, `%` | still candidates for conversion; changing the unit of a sensor that already has statistics costs the user a `units_changed` repair |
| `J`, `C` | running totals, which need `TOTAL_INCREASING` rather than `MEASUREMENT` |
| `rad` | circular, so an arithmetic mean points the wrong way |

Two path rules apply on top of the unit:

- Paths with a `setpoint`, `warn`, `fault`, `limit` or `nominal` word are configuration
  rather than measurements. Words are matched on dot and camelCase boundaries, so
  `temperature.warnUpper` is excluded while the instance id in
  `electrical.chargers.default.voltage` is not.
- `revolutions` is excluded: `Hz` is settled for AC frequency, but a rotation rate is
  still a candidate for an RPM conversion.

An explicit mapping always wins, and a `state_class` already stored in the entity
registry is never replaced.

## Primrose Snapshot (as discovered in HA)

Generated from `http://primrose.local:3000/signalk/v1/api/vessels/self` using current discovery logic.

Generated at: 2026-03-19 11:17:01Z

| path | name | unit |
|---|---|---|
| `design.airHeight` | `Air Height` | `m` |
| `design.beam` | `Beam` | `m` |
| `design.bowAnchorRollerHeight` | `Bow Anchor Roller Height` | `m` |
| `electrical.displays.navico.default.brightness` | `Default Brightness` | `ratio` |
| `electrical.displays.navico.group1.brightness` | `Group1 Group 1 Brightness` | `ratio` |
| `electrical.displays.navico.group2.brightness` | `Group2 Group 2 Brightness` | `ratio` |
| `electrical.displays.navico.group3.brightness` | `Group3 Group 3 Brightness` | `ratio` |
| `electrical.displays.navico.group4.brightness` | `Group4 Group 4 Brightness` | `ratio` |
| `electrical.displays.navico.group5.brightness` | `Group5 Group 5 Brightness` | `ratio` |
| `electrical.displays.navico.group6.brightness` | `Group 6 Brightness` | `ratio` |
| `electrical.displays.raymarine.cockpit.brightness` | `Cockpit Brightness` | `ratio` |
| `electrical.displays.raymarine.cockpit.color` | `Cockpit Color` | `` |
| `electrical.displays.raymarine.flybridge.brightness` | `Flybridge Brightness` | `ratio` |
| `electrical.displays.raymarine.flybridge.color` | `Flybridge Color` | `` |
| `electrical.displays.raymarine.group1.brightness` | `Group1 Group 1 Brightness` | `ratio` |
| `electrical.displays.raymarine.group1.color` | `Group 1 Color` | `` |
| `electrical.displays.raymarine.group2.brightness` | `Group2 Group 2 Brightness` | `ratio` |
| `electrical.displays.raymarine.group2.color` | `Group 2 Color` | `` |
| `electrical.displays.raymarine.group3.brightness` | `Group3 Group 3 Brightness` | `ratio` |
| `electrical.displays.raymarine.group3.color` | `Group 3 Color` | `` |
| `electrical.displays.raymarine.group4.brightness` | `Group4 Group 4 Brightness` | `ratio` |
| `electrical.displays.raymarine.group4.color` | `Group 4 Color` | `` |
| `electrical.displays.raymarine.group5.brightness` | `Group5 Group 5 Brightness` | `ratio` |
| `electrical.displays.raymarine.group5.color` | `Group 5 Color` | `` |
| `electrical.displays.raymarine.helm1.brightness` | `Helm 1 Brightness` | `ratio` |
| `electrical.displays.raymarine.helm1.color` | `Helm 1 Color` | `` |
| `electrical.displays.raymarine.helm1.nightMode.state` | `Raymarine Helm 1 Night Mode` | `bool` |
| `electrical.displays.raymarine.helm2.brightness` | `Helm 2 Brightness` | `ratio` |
| `electrical.displays.raymarine.helm2.color` | `Helm 2 Color` | `` |
| `electrical.displays.raymarine.mast.brightness` | `Mast Brightness` | `ratio` |
| `electrical.displays.raymarine.mast.color` | `Mast Color` | `` |
| `electrical.displays.raymarine.none.brightness` | `None Brightness` | `ratio` |
| `electrical.displays.raymarine.none.color` | `None Color` | `` |
| `entertainment.device.fusion1.state` | `Entertainment Device Fusion1 State` | `` |
| `environment.current.drift` | `Current Drift` | `` |
| `environment.current.driftImpact` | `Current Drift Impact` | `` |
| `environment.current.setMagnetic` | `Current Set Magnetic` | `` |
| `environment.current.setTrue` | `Current Set True` | `` |
| `environment.depth.transducerToKeel` | `Depth Transducer To Keel` | `m` |
| `environment.inside.airquality` | `Inside Airquality` | `` |
| `environment.inside.gas` | `Inside Gas` | `` |
| `environment.inside.humidity` | `Inside Humidity` | `` |
| `environment.inside.pressure` | `Inside Pressure` | `hPa` |
| `environment.inside.temperature` | `Inside Temperature` | `degC` |
| `environment.water.temperature` | `Water Temperature` | `degC` |
| `environment.wind.angleApparent` | `AWA` | `°` |
| `environment.wind.angleTrueGround` | `TWA Ground` | `°` |
| `environment.wind.angleTrueWater` | `TWA` | `°` |
| `environment.wind.directionTrue` | `GWD` | `°` |
| `environment.wind.speedApparent` | `AWS` | `kn` |
| `environment.wind.speedOverGround` | `GWS` | `kn` |
| `environment.wind.speedTrue` | `TWS` | `kn` |
| `navigation.course.calcValues.bearingMagnetic` | `Course Calc Values Bearing Magnetic` | `°` |
| `navigation.course.calcValues.bearingTrackMagnetic` | `Course Calc Values Bearing Track Magnetic` | `°` |
| `navigation.course.calcValues.bearingTrackTrue` | `Course Calc Values Bearing Track True` | `°` |
| `navigation.course.calcValues.bearingTrue` | `Course Calc Values Bearing True` | `°` |
| `navigation.course.calcValues.calcMethod` | `Course Calc Values Calc Method` | `` |
| `navigation.course.calcValues.crossTrackError` | `Course Calc Values Cross Track Error` | `m` |
| `navigation.course.calcValues.distance` | `Course Calc Values Distance` | `m` |
| `navigation.course.calcValues.estimatedTimeOfArrival` | `Course Calc Values Estimated Time Of Arrival` | `` |
| `navigation.course.calcValues.previousPoint.distance` | `Course Calc Values Previous Point Distance` | `m` |
| `navigation.course.calcValues.route.distance` | `Course Calc Values Route Distance` | `m` |
| `navigation.course.calcValues.route.estimatedTimeOfArrival` | `Course Calc Values Route Estimated Time Of Arrival` | `` |
| `navigation.course.calcValues.route.timeToGo` | `Course Calc Values Route Time To Go` | `s` |
| `navigation.course.calcValues.targetSpeed` | `Course Calc Values Target Speed` | `m/s` |
| `navigation.course.calcValues.timeToGo` | `Course Calc Values Time To Go` | `s` |
| `navigation.course.calcValues.velocityMadeGood` | `Course Calc Values Velocity Made Good` | `m/s` |
| `navigation.courseGreatCircle.activeRoute.startTime` | `Course Great Circle Active Route Start Time` | `` |
| `navigation.courseGreatCircle.bearingTrackTrue` | `Course Great Circle Bearing Track True` | `°` |
| `navigation.courseGreatCircle.crossTrackError` | `Course Great Circle Cross Track Error` | `m` |
| `navigation.courseGreatCircle.nextPoint.arrivalCircle` | `Course Great Circle Next Point Arrival Circle` | `` |
| `navigation.courseGreatCircle.nextPoint.bearingTrue` | `Course Great Circle Next Point Bearing True` | `°` |
| `navigation.courseGreatCircle.nextPoint.distance` | `Course Great Circle Next Point Distance` | `m` |
| `navigation.courseGreatCircle.nextPoint.timeToGo` | `Course Great Circle Next Point Time To Go` | `s` |
| `navigation.courseGreatCircle.nextPoint.velocityMadeGood` | `Course Great Circle Next Point Velocity Made Good` | `m/s` |
| `navigation.courseOverGroundMagnetic` | `COG Magnetic` | `°` |
| `navigation.courseOverGroundTrue` | `COG` | `°` |
| `navigation.courseRhumbline.activeRoute.startTime` | `Course Rhumbline Active Route Start Time` | `` |
| `navigation.courseRhumbline.nextPoint.arrivalCircle` | `Course Rhumbline Next Point Arrival Circle` | `` |
| `navigation.currentRoute.name` | `Current Route Name` | `` |
| `navigation.datetime` | `Datetime` | `` |
| `navigation.gnss.antennaAltitude` | `Gnss Antenna Altitude` | `m` |
| `navigation.gnss.geoidalSeparation` | `Gnss Geoidal Separation` | `` |
| `navigation.gnss.horizontalDilution` | `Gnss Horizontal Dilution` | `` |
| `navigation.gnss.integrity` | `Gnss Integrity` | `` |
| `navigation.gnss.methodQuality` | `Gnss Method Quality` | `` |
| `navigation.gnss.satellites` | `Gnss Satellites` | `` |
| `navigation.gnss.type` | `Gnss Type` | `` |
| `navigation.headingMagnetic` | `HDM` | `°` |
| `navigation.headingTrue` | `HDT` | `°` |
| `navigation.leewayAngle` | `Leeway Angle` | `°` |
| `navigation.log` | `Log` | `m` |
| `navigation.magneticVariation` | `Magnetic Variation` | `°` |
| `navigation.position` | `Position` | `` |
| `navigation.rateOfTurn` | `Rate Of Turn` | `rad/s` |
| `navigation.speedOverGround` | `SOG` | `kn` |
| `navigation.speedThroughWater` | `STW` | `kn` |
| `navigation.speedThroughWaterReferenceType` | `Speed Through Water Reference Type` | `` |
| `navigation.trip.log` | `Trip Log` | `m` |
| `noforeignland.savepoint` | `Noforeignland Savepoint` | `` |
| `noforeignland.savepoint_local` | `Noforeignland Savepoint local` | `` |
| `noforeignland.sent_to_api` | `Noforeignland Sent to api` | `` |
| `noforeignland.sent_to_api_local` | `Noforeignland Sent to api local` | `` |
| `noforeignland.status` | `Noforeignland Status` | `` |
| `noforeignland.status_boolean` | `Noforeignland Status boolean` | `` |
| `performance.gybeAngle` | `Gybe Angle` | `°` |
| `performance.gybeAngleTargetSpeed` | `Gybe Angle Target Speed` | `m/s` |
| `performance.gybeAngleVelocityMadeGood` | `Gybe Angle Velocity Made Good` | `m/s` |
| `performance.leeway` | `Leeway` | `°` |
| `performance.polarSpeed` | `Polar Speed` | `m/s` |
| `performance.polarSpeedRatio` | `Polar Speed Ratio` | `ratio` |
| `performance.targetAngle` | `Target Angle` | `°` |
| `performance.targetSpeed` | `Target Speed` | `m/s` |
| `performance.velocityMadeGood` | `Velocity Made Good` | `m/s` |
| `performance.velocityMadeGoodToWaypoint` | `Velocity Made Good To Waypoint` | `m/s` |
| `sensors.ais.class` | `Ais Class` | `` |
| `sensors.ais.fromBow` | `Ais From Bow` | `` |
| `sensors.ais.fromCenter` | `Ais From Center` | `` |
| `sensors.gps.fromBow` | `Gps From Bow` | `` |
| `steering.autopilot.state` | `Autopilot State` | `` |
| `steering.autopilot.target.headingMagnetic` | `Autopilot Target Heading Magnetic` | `°` |
| `steering.autopilot.target.windAngleApparent` | `Autopilot Target Wind Angle Apparent` | `°` |
| `steering.rudderAngle` | `Rudder Angle` | `°` |
