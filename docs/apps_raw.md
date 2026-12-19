# Installed apps (Apps screen > Mis aplicaciones, left to right)

| # | name | id | version | id answered by the TV |
|---|---|---|---|---|
| 1 | Pluto TV | 3201808016802 | 10.11.2 | yes |
| 2 | Claro video | 3201605009454 | found by id search 2026-12-18 | tile added, launch not yet tested |
| 3 | HBO Max | 3201601007230 | 54.10.0 | yes |
| 4 | Netflix | 3201907018807 | 70.23.15090 | yes |
| 5 | Prime Video | 3201910019365 | 5.3.22 | yes |
| 6 | Disney+ | 3201901017640 | 26.4.0 | yes |
| 7 | YouTube | 111299001912 | 2.1.513 | yes |
| 8 | Apple TV | 3201807016597 | 17.0.0 | yes |
| 9 | Browser (Internet) | 3202010022079 | 4.5.08040 | yes |
| 10 | Gallery | 3201710015037 | 3.0.76 | yes |
| 11 | Samsung Promotion | id unknown | ? | no |
| 12 | MUBI | id unknown | ? | no |
| 13 | Tubi | 3201504001965 | 2.0.31 | yes |
| 14 | ViX | 3202009021815 | found by id search 2026-12-18 | tile added, launch not yet tested |
| 15 | Spotify | 3201606009684 | 2.1.71 | yes |
| 16 | Xbox | 3202203026799 | 4.55.962 | yes |
| 17 | Security Center | 3202009021877 | 1.1.14 | yes |
| 18 | e-Manual | id unknown | ? | no |
| 19 | HBO Max (second tile) | 3202301029760 | 22.1.0 | yes |
| 20 | STAR+ | id unknown | ? | no |
| 21 | Weverse | 3202012022420 | found by id search 2026-12-18 | no tile |

Home bar, left to right: Config., Origen, Buscar, Apps, Inicio, ad tile, Samsung TV Plus, TV en vivo (Aire), MUBI, Spotify, HBO Max, Prime Video, Disney+, Netflix, YouTube, Tubi, ViX, Claro video, Pluto TV, Apple TV.

Which of the two HBO Max ids belongs to which tile is not confirmed.

MUBI, ViX and Claro video: no id in the public Tizen lists was answered by this TV, so they are left out of the
app grid (2026-12-16).

2026-12-18: read-only id search from the Mac (GET /api/v2/applications/3YYYYMMNNNNNN, counters within ±400 of
the value expected for each month 2014-2025, 105,670 ids, 37 min). Found Claro video 3201605009454, plus Ad Player,
HBO Max 3201601007230, Samsung Promotion, Apple AirPlay, Xbox 3202203026799 and system services. MUBI and ViX were not
in that window; a ±1500 search over 2017-2025 is the next step.
Second pass (±1500 around the expected counter, 2017-2025, 237,708 ids, 74 min): ViX 3202009021815, Weverse
3202012022420, Samsung TV Plus 3202006020992, Star+ 3202107024432, Gallery 3201710015037, Browser 3202010022079 and
system services. MUBI was not found in either pass: its id may lie outside these windows (before 2017, or a counter
far from the trend).
