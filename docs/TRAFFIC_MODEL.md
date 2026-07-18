# Pedestrian traffic and work-clock model

## Purpose and claims

Rush Hour Kitchen uses a deterministic, behaviorally calibrated pedestrian
model. It is intended to make choices such as “Financial District at lunch” or
“Lower East Side on Friday night” behave plausibly. It is **not** a live feed,
an exact pedestrian count, or a block-level forecast. Absolute counts from
different public sources are not directly comparable, so the game uses them to
calibrate relative shapes by hour, weekday, land use, and neighborhood.

The simulation covers all 24 hours in 15-minute buckets. Campaign day 1 is
Monday. A shift may begin on one day and finish on the next; every system uses
the same `(day, minute-of-day)` clock.

## Model

`content/traffic_map.json` is the walkable graph. Transit stops and gates are
origins, land-use zones are attractions, and edges follow the displayed street
geometry. `content/traffic_profiles.json` holds hourly curves for ordinary
weekdays, Friday, Saturday, and Sunday, plus explicit per-weekday adjustments
for every activity profile and transit. Monday is softer, Tuesday/Wednesday
favor office travel, Thursday builds mixed-commercial/night activity, Friday
leans into evening trade, Saturday favors leisure/nightlife, and Sunday favors
residential and park trips. `content/neighborhoods.json` assigns each district
an activity profile and a modest scale factor.

`game/traffic.py` executes an agent model in cohorts:

1. Subway, bus, and gate cohorts enter in each 15-minute bucket.
2. A gravity model chooses destinations from zone size, current hourly
   attraction, weather, events, and walking distance.
3. Three seeded, jittered shortest-path variants distribute each cohort over
   parallel streets rather than funneling everybody onto one edge.
4. Zones produce return trips to transit throughout the day. A baseline return
   population represents trips that started before midnight.
5. Smaller zone-to-zone cohorts represent lunch, shopping, parks, recreation,
   and nightlife that are not simple commutes.

The random seed fixes routes and daily variation, so the same run is
reproducible and traffic patterns can be learned. Weather and timed city events
change volume without destroying the stable street hierarchy. Brooklyn uses a
denser authored lattice following the displayed bridge landings, Atlantic and
Flatbush spines, Prospect Park ring, north-Brooklyn corridors, and Red Hook
streets; the raster map art remains the source of truth for graph geometry.

## Timed city events

`content/traffic_events.json` defines event templates, weekday eligibility,
locations, duration ranges, spatial radius, strength, marker style, and
player-facing copy. The schedule is resolved when parking is committed, after
the work window is final. A separate seeded event RNG places one event in every
consecutive four-hour piece of the selected shift, then fills the campaign day
to three–five event starts. This guarantees useful mid-shift decisions without
making slider dragging regenerate the city.

Resolved events use absolute campaign-minute start/end values, so a Friday
night event can remain active after midnight on Saturday. Venue events have
arrival and departure waves; markets, festivals, and nightlife use sustained
local attraction; transit disruptions temporarily suppress one source and
divert part of its riders to the nearest open station. Effects use spatial
falloff and apply only during active 15-minute buckets. Routes remain cached
and stable—the events alter cohort volumes and destinations, not the street
hierarchy.

During service, the HUD announces newly active events beside the street-map
control and keeps a badge visible until their duration expires. The live map
shows active areas and can scrub backward without pausing service; future time
remains capped at “now.” The end-of-day report lists all events and draws their
duration bands for historical review. District names stay white over the gray
map for legibility.

The report's ranked district list is scrollable and selectable. Choosing a
district—on the map or in the list—updates its 24-hour chart, seven-day trend,
day total, comparison with its recent average, and peak time. This exposes the
same simulated data used by customer generation rather than a separate summary
estimate.

## Neighborhood behavior

- Midtown and the Financial District use office-core curves: strong weekday
  commute/lunch peaks and a sharp evening decline.
- Union Square, Hell's Kitchen, and other mixed districts stay active across
  more of the day.
- Village/SoHo and the Lower East Side use nightlife curves. Friday and
  Saturday remain elevated through midnight and into the early morning.
- Central Park and tourist areas peak in daylight and gain weekend traffic;
  rain reduces their pull.
- Residential districts have flatter weekends and stronger morning/evening
  local movement.
- Long Island City uses an industrial/commuter curve with weekday shift peaks.

These are editable content values, not Python special cases.

## Coupling traffic to gameplay

The player chooses a start time in 30-minute steps and a duration from one to
ten hours. Ten game hours take 180 real seconds; shorter shifts are
proportional (`duration / 600 * 180`). The HUD clock, live map, closing time,
spot demand, rivals, and customer schedule all derive from this mapping.

At closing time, new walk-ups stop and the clock changes to a six-second
real-time closing countdown for customers already in the queue. The shift ends
as soon as the queue clears; any customers still waiting when the countdown
expires are recorded as lost sales. This keeps the displayed clock honest while
preventing a late arrival from stalling the day transition.

The expensive citywide cohort field is generated deterministically after the
shift and event schedule are committed, then sampled and interpolated at the
live shift clock. While the street map
is open, that clock, moving pedestrian dots, customer patience, cooking, and
the rest of service gameplay continue to advance; the map is a live view, not a
pause screen or a frozen snapshot.

For each selected quarter-hour, passing flow at the parked curb is compared
with the 70th-percentile intersection for that same day and time. The level's
`walkups_per_hour` is a game-balance conversion rate from passing pedestrians
to potential customers. The normalized curb ratio determines arrival density,
the neighborhood determines customer types, and a rival takes a fixed share at
exceptionally strong pitches. Raw pedestrian counts are therefore never
mistaken for food-truck customers.

## Evidence used

- [NYC DOT Transportation Information Management System](https://dottims.nyc.gov/)
  and [NYC DOT data feeds](https://www.nyc.gov/html/dot/html/about/datafeeds.shtml)
  establish the count types, locations, and limits of the city's pedestrian
  count program.
- [NYC DOT Street Activity Sensors](https://www.nyc.gov/html/dot/html/about/street-activity-sensor.shtml)
  support continuous time-of-day measurement rather than treating one peak as
  a whole day.
- Sevtsuk et al.'s NYC model, summarized by
  [MIT News](https://news.mit.edu/2026/new-model-maps-foot-traffic-new-york-city-0206),
  supports gravity/routing methodology, weekday/weekend separation, and the
  relative strength of Midtown, the Financial District, and Greenwich Village.
- [Exploring Walking Behavior in NYC Using Hourly Pedestrian Count Data](https://doi.org/10.3390/su12197863)
  reports commute peaks in office streets and a flatter weekend plateau in
  residential settings.
- [Flatiron Public Life Data Findings](https://flatironnomad.nyc/wp-content/uploads/2022/05/Flatiron-District-Public-Life-Data-Findings.pdf)
  supports weekday lunch/happy-hour peaks and more dispersed weekend activity.
- NYC's [Nightlife Economic Impact Study](https://www.nyc.gov/site/mome/news/01242019-nightlife-study.page)
  defines nightlife as 6 PM–6 AM, while the
  [Lower East Side Quality of Life plan](https://www.nyc.gov/site/mome/nightlife/les-improvement-plan.page)
  identifies the area as a dense nightlife district with activity through bar
  closing.
- [NYC TLC trip records](https://home4.nyc.gov/site/tlc/about/tlc-trip-record-data.page)
  provide timestamped neighborhood-scale mobility data and are an appropriate
  overnight activity proxy where pedestrian counters are sparse.

## Limitations

Public pedestrian data are sparse overnight, observed in different years, and
often cover only selected corridors or peak hours. Taxi trips are mobility
proxies, not pedestrians. Weather is categorical, the graph is deliberately
simplified, holidays and seasons are not independently calibrated, event
schedules are intentionally tailored to the selected shift for gameplay pacing,
and the simulation does not ingest live conditions. The tests therefore verify
directional claims (office weekday peaks, weekend parks, Friday/Saturday
nightlife, rain effects, and nonzero overnight movement), determinism, and
clock synchronization—not false numeric precision.
