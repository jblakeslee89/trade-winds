# 2026 decision-tools audit: generated tables

Regenerate with `run_audit.py`. Values are rest-of-season SGP unless labeled pts (roto points).

## Q1 summary

| tw_adds | swaps | il_covers | add_only | standalone_drops | trades | units_spent | in_player_missing_from_default_projections | sum_realized_delta_swaps | sum_tenure_delta_all_adds | sum_realized_trade_delta |
|---|---|---|---|---|---|---|---|---|---|---|
| 85 | 61 | 16 | 8 | 23 | 9 | 110 | 10 | 41.6 | 43.9 | 14.2 |

## Q1 sign accuracy (TW swaps, realized |delta| >= 0.25 SGP)

| sample | predictor | n | sign_hit_rate |
|---|---|---|---|
| TW add/drop swaps | est_default_delta | 48 | 0.46 |
| TW add/drop swaps | est_ros_delta | 49 | 0.41 |
| TW add/drop swaps | ytd_delta | 49 | 0.61 |

## Q1 TW ledger (adds)

| date | kind | player_in | bid | player_out | il_player | in_found_default | est_default_delta | est_ros_delta | realized_delta | realized_pts_delta | tenure_delta | miss_cause_in |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-04-06 | il_cover | Denzel Clarke | 2.0 | None | Jared Triolo | True | 6.98 | 6.98 | 0.35 | 1.0 | 0.0 | playing time / injury |
| 2026-04-06 | swap | Reynaldo Lopez | 5.0 | Taylor Rogers | None | True | 0.62 | 0.62 | -1.2 | 0.5 | 0.19 | performance (rates) |
| 2026-04-13 | swap | J.T. Realmuto | 0.0 | Gabriel Moreno | None | True | 0.13 | 0.13 | -7.2 | -2.5 | 0.44 | performance (rates) |
| 2026-04-13 | add_only | Sean Murphy | 0.0 | None | None | True | 4.87 | 4.87 | 0.68 | 3.0 | -0.17 | playing time / injury |
| 2026-04-13 | swap | Gavin Sheets | 1.0 | Denzel Clarke | None | True | -0.51 | -0.51 | 4.52 | 9.0 | 0.2 | performance (rates) |
| 2026-04-13 | swap | Eduardo Rodriguez | 4.0 | Michael Burrows | None | True | -0.71 | -0.71 | 8.5 | 8.0 | 0.1 | performance (rates) |
| 2026-04-13 | swap | Bryan Baker | 7.0 | Shane Baz | None | True | -2.18 | -2.18 | 6.17 | 4.0 | 2.48 | closer role change |
| 2026-04-20 | swap | Casey Schmitt | 1.0 | TJ Friedl | None | True | -5.53 | -5.53 | 7.0 | 12.0 | 7.0 | performance (rates) |
| 2026-04-20 | swap | Gary Sanchez | 1.0 | J.T. Realmuto | None | True | -5.13 | -5.13 | -1.54 | -0.5 | 0.13 | performance (rates) |
| 2026-04-20 | swap | Abner Uribe | 5.0 | Ryan Walker | None | True | -0.95 | -0.95 | 5.72 | 6.0 | 0.91 | closer role change |
| 2026-04-27 | swap | Ronny Mauricio | 1.0 | Gavin Sheets | None | True | -4.33 | -2.67 | -3.54 | -2.5 | -3.38 | playing time / injury |
| 2026-04-27 | swap | Dalton Rushing | 2.0 | Matt Wallner | None | True | -5.02 | -3.91 | 2.22 | 4.5 | -0.2 | performance (rates) |
| 2026-04-27 | swap | Jack Perkins | 3.0 | Reynaldo Lopez | None | True | -4.07 | -3.25 | -1.13 | 1.5 | -0.2 | playing time (more than projected) |
| 2026-04-27 | swap | Louie Varland | 7.0 | Aaron Nola | None | True | -3.25 | -2.9 | 5.78 | 5.0 | 5.78 | closer role change |
| 2026-04-27 | swap | Payton Tolle | 22.0 | Eduardo Rodriguez | None | True | -2.42 | -0.4 | -0.43 | 0.5 | -0.43 | performance (rates) |
| 2026-05-04 | add_only | Jose Berrios | 0.0 | None | None | True | 3.03 | 3.72 | 0.0 | -0.0 | 0.0 | playing time / injury |
| 2026-05-04 | add_only | Javier Baez | 0.0 | None | None | True | 5.03 | 3.86 | 1.35 | 3.0 | 0.79 | playing time / injury |
| 2026-05-04 | swap | Martin Perez | 0.0 | Casey Mize | None | True | -3.97 | -3.9 | 1.97 | 2.5 | -0.74 | playing time (more than projected) |
| 2026-05-04 | il_cover | Logan Henderson | 2.0 | None | Casey Mize | True | 3.11 | 2.62 | 8.23 | 8.0 | 1.37 | performance (rates) |
| 2026-05-04 | swap | JR Ritchie | 3.0 | Ranger Suarez | None | True | -4.97 | -4.28 | -4.55 | -6.5 | -4.37 | performance (rates) |
| 2026-05-04 | il_cover | Nate Lowe | 6.0 | None | Ronny Mauricio | True | 1.9 | 1.97 | 5.07 | 9.0 | 1.39 | playing time (more than projected) |
| 2026-05-11 | swap | Christian Scott | 2.0 | Jack Perkins | None | True | 0.18 | 0.07 | 3.95 | 3.5 | 1.61 | playing time (more than projected) |
| 2026-05-11 | il_cover | Connor Prielipp | 2.0 | None | Tarik Skubal | True | 1.41 | 2.38 | 2.53 | 4.0 | -0.42 | performance (rates) |
| 2026-05-11 | swap | Ryan Waldschmidt | 8.0 | Ernie Clement | None | True | -6.47 | -6.36 | -1.73 | -1.0 | -1.72 | playing time (more than projected) |
| 2026-05-11 | swap | Bryce Eldridge | 8.0 | Dominic Canzone | None | True | -1.87 | -1.73 | -0.64 | -1.0 | -0.82 | playing time (more than projected) |
| 2026-05-18 | add_only | Denzel Clarke | 0.0 | None | None | True | 5.29 | 3.31 | 0.08 | -0.0 | 0.0 | playing time / injury |
| 2026-05-18 | il_cover | Ernie Clement | 0.0 | None | Jose Caballero | True | 7.33 | 6.95 | 5.29 | 10.0 | 3.59 | performance (rates) |
| 2026-05-25 | swap | Yohendrick Pinango | 0.0 | Marcell Ozuna | None | False | -5.73 | -5.08 | 0.05 | 0.5 | 0.63 | playing time (more than projected) |
| 2026-05-25 | swap | Gabriel Moreno | 1.0 | Dalton Rushing | None | True | 3.68 | 2.91 | 8.24 | 12.0 | 8.2 | performance (rates) |
| 2026-06-01 | swap | Paul Goldschmidt | 0.0 | Yohendrick Pinango | None | True | 4.04 | 4.23 | 3.71 | 6.0 | 2.61 | performance (rates) |
| 2026-06-01 | swap | Martin Perez | 0.0 | Connor Prielipp | None | True | -1.07 | -1.55 | 0.32 | -1.0 | 0.29 | playing time (more than projected) |
| 2026-06-01 | il_cover | Troy Melton | 0.0 | None | Casey Mize | True | 1.2 | 1.12 | 5.46 | 5.0 | 5.85 | playing time (more than projected) |
| 2026-06-01 | il_cover | Gage Jump | 2.0 | None | Logan Henderson | True | 1.04 | 1.14 | 2.16 | 3.0 | 1.99 | playing time (more than projected) |
| 2026-06-15 | il_cover | Yohendrick Pinango | 0.0 | None | Daulton Varsho | False |  | 0.01 | 0.05 | 0.5 | -0.02 | playing time (more than projected) |
| 2026-06-22 | il_cover | Colt Keith | 0.0 | None | Denzel Clarke | True | 4.31 | 4.64 | 3.05 | 5.0 | 0.08 | performance (rates) |
| 2026-06-22 | swap | Javier Assad | 0.0 | Randy Vasquez | None | True | -0.16 | -0.98 | -0.68 | -0.0 | 0.98 | playing time (more than projected) |
| 2026-06-29 | swap | Elvis Alvarado | 2.0 | Christian Scott | None | True | 0.39 | -0.74 | 0.0 | -0.5 | -0.05 | playing time (more than projected) |
| 2026-07-06 | il_cover | Mark Vientos | 0.0 | None | Javier Baez | True | 3.4 | 2.72 | 0.54 | 1.0 | 0.6 | playing time / injury |
| 2026-07-06 | swap | Reynaldo Lopez | 0.0 | Javier Assad | None | True | 1.75 | 1.51 | -1.99 | -2.0 | -0.31 | playing time / injury |
| 2026-07-06 | swap | Shane Drohan | 0.0 | Martin Perez | None | True | 0.82 | 0.52 | -0.51 | 1.5 | 0.44 | performance (rates) |
| 2026-07-06 | swap | Brandon Sproat | 2.0 | Elvis Alvarado | None | True | 0.39 | 0.38 | -2.9 | -4.0 | -0.07 | playing time / injury |
| 2026-07-16 | il_cover | Jacob Gonzalez | 1.0 | None | Mark Vientos | False |  | 1.19 | 1.44 | 4.5 | 0.54 | performance (rates) |
| 2026-07-20 | swap | Jacob Webb | 0.0 | Martin Perez | None | True | 0.64 | -0.28 | -0.17 | 0.5 | 0.09 | performance (rates) |
| 2026-07-20 | il_cover | Zach Thornton | 0.0 | None | Martin Perez | False |  | 0.4 | 0.0 | -0.0 | 0.0 | playing time / injury |
| 2026-07-20 | add_only | A.J. Smith-Shawver | 0.0 | None | None | True | 0.12 | 0.24 | -0.4 | -0.5 | -0.12 | playing time (more than projected) |
| 2026-07-27 | swap | Tyler Tolbert | 0.0 | Jacob Gonzalez | None | True | 0.69 | -0.22 | 1.18 | 2.0 | 0.35 | playing time (more than projected) |
| 2026-07-27 | swap | Brady Singer | 1.0 | Reynaldo Lopez | None | True | -0.02 | -0.19 | -1.63 | -1.0 | -0.3 | performance (rates) |
| 2026-07-27 | swap | Zach Thornton | 4.0 | Brandon Sproat | None | False | -0.97 | -1.15 | 0.53 | -0.5 | -0.04 | playing time / injury |
| 2026-08-03 | swap | Camilo Doval | 0.0 | Zach Thornton | None | True | 1.07 | 0.61 | 0.46 | -0.5 | 0.23 | performance (rates) |
| 2026-08-03 | il_cover | Tyrone Taylor | 0.0 | None | Byron Buxton | True | 1.11 | 0.63 | 2.29 | 2.5 | 0.02 | playing time (more than projected) |
| 2026-08-03 | il_cover | Luis Rengifo | 0.0 | None | Bobby Witt | True | 2.07 | 0.25 | 1.15 | 3.0 | 1.25 | playing time (more than projected) |
| 2026-08-03 | add_only | Curtis Mead | 0.0 | None | None | True | 0.23 | 1.8 | 0.0 | -0.0 | 0.0 | playing time / injury |
| 2026-08-03 | swap | Erik Miller | 1.0 | Brady Singer | None | True | -0.88 | -0.52 | 3.49 | 3.5 | 0.18 | performance (rates) |
| 2026-08-10 | swap | Matt McLain | 0.0 | Luis Lara | None | True | 2.83 | 2.22 | 0.08 | 3.5 | -0.13 | performance (rates) |
| 2026-08-10 | swap | Hector Rodriguez | 0.0 | Paul Goldschmidt | None | False | -1.64 | -1.67 | 0.94 | 3.5 | -0.22 | playing time (more than projected) |
| 2026-08-10 | swap | Kaelen Culpepper | 0.0 | Tyler Tolbert | None | False | -0.53 | -0.22 | 0.44 | 0.5 | 0.57 | playing time (more than projected) |
| 2026-08-10 | swap | Hayden Wesneski | 0.0 | Camilo Doval | None | True | -0.64 | -0.61 | 2.48 | 3.0 | -0.03 | playing time (more than projected) |
| 2026-08-10 | swap | Dylan Smith | 2.0 | Erik Miller | None | True | -0.6 | -0.35 | -0.86 | -0.5 | -0.16 | performance (rates) |
| 2026-08-17 | swap | Steven Cruz | 0.0 | Dylan Smith | None | True | 0.17 | -0.07 | 0.55 | 1.5 | -0.17 | performance (rates) |
| 2026-08-17 | add_only | Justin Martinez | 0.0 | None | None | True | 0.24 | 0.4 | 1.57 | 2.5 | 0.11 | playing time (more than projected) |
| 2026-08-17 | add_only | Felix Bautista | 0.0 | None | None | True | 0.15 | 0.19 | -0.22 | -0.5 | 0.0 | performance (rates) |
| 2026-08-17 | swap | Kodai Senga | 0.0 | Hayden Wesneski | None | True | 0.95 | 0.53 | -1.91 | -2.0 | -0.62 | closer role change |
| 2026-08-17 | swap | Tim Tawa | 0.0 | Jose Caballero | None | True | -1.12 | -2.06 | 0.95 | 2.0 | 0.85 | playing time (more than projected) |
| 2026-08-17 | swap | Hogan Harris | 1.0 | Bailey Ober | None | True | -0.4 | -0.15 | 1.1 | 1.0 | -0.25 | performance (rates) |
| 2026-08-24 | swap | Eric Lauer | 0.0 | Kodai Senga | None | True | -0.56 | -0.34 | -1.48 | -3.5 | -0.22 | performance (rates) |
| 2026-08-24 | swap | Rafael Flores | 0.0 | Luis Rengifo | None | True | -1.21 | -0.05 | 1.72 | 4.0 | 0.28 | playing time (more than projected) |
| 2026-08-31 | swap | Tyler Tolbert | 0.0 | Daulton Varsho | None | True | -1.26 | -1.13 | -0.24 | -1.0 | -0.31 | performance (rates) |
| 2026-08-31 | il_cover | Jonah Cox | 0.0 | None | Byron Buxton | False |  | 0.17 | 2.1 | 4.5 | 2.19 | playing time (more than projected) |
| 2026-08-31 | swap | Freddy Peralta | 0.0 | Hogan Harris | None | True | 0.64 | 0.65 | 1.35 | 1.5 | 1.35 | performance (rates) |
| 2026-08-31 | swap | Andrew Painter | 0.0 | Eric Lauer | None | True | 0.06 | 0.13 | 1.37 | 1.5 | 0.97 | playing time (more than projected) |
| 2026-09-07 | swap | Nathan Lukes | 0.0 | Jac Caglianone | None | True | -0.38 | -0.46 | -0.11 | -0.0 | -0.03 | performance (rates) |
| 2026-09-07 | swap | Andrew Kittredge | 0.0 | Steven Cruz | None | True | 0.21 | 0.14 | -0.1 | 0.5 | -0.49 | performance (rates) |
| 2026-09-14 | swap | Didier Fuentes | 0.0 | Troy Melton | None | True | 0.01 | -0.05 | 0.49 | 0.5 | 0.65 | performance (rates) |
| 2026-09-14 | swap | Garrett Whitlock | 0.0 | Andrew Painter | None | True | 0.12 | 0.13 | -0.23 | -1.0 | -0.23 | performance (rates) |
| 2026-09-14 | swap | Donovan Walton | 0.0 | Kaelen Culpepper | None | False | 0.0 | 0.04 | 0.69 | 1.5 | 0.71 | playing time (more than projected) |
| 2026-09-14 | swap | Max Muncy | 0.0 | Matt McLain | None | True | -0.23 | -0.08 | 0.27 | 0.5 | 0.67 | performance (rates) |
| 2026-09-14 | swap | Rafael Flores | 0.0 | Mark Vientos | None | True | -0.51 | -0.39 | 0.99 | 1.0 | 1.07 | playing time (more than projected) |
| 2026-09-14 | swap | Daulton Varsho | 0.0 | Tyler Tolbert | None | True | 0.61 | 0.54 | -0.07 | 0.5 | -0.16 | playing time / injury |
| 2026-09-14 | il_cover | Yainer Diaz | 0.0 | None | Esmerlyn Valdez | True | 0.65 | 0.4 | 1.32 | 3.0 | 1.15 | playing time (more than projected) |
| 2026-09-14 | swap | Kodai Senga | 1.0 | Andrew Kittredge | None | True | 0.15 | 0.02 | -0.53 | -1.0 | -0.59 | performance (rates) |
| 2026-09-21 | swap | Adrian Morejon | 0.0 | Didier Fuentes | None | True | 0.07 | 0.05 | 0.3 | 0.5 | 0.3 | performance (rates) |
| 2026-09-21 | swap | Juan Morillo | 0.0 | Kodai Senga | None | True | -0.14 | -0.04 | -0.23 | -0.5 | -0.09 | performance (rates) |
| 2026-09-21 | swap | Ryan Rolison | 0.0 | Yoendrys Gomez | None | True | -0.05 | -0.09 | -0.63 | -2.0 | -0.63 | performance (rates) |
| 2026-09-21 | swap | Jesus Sanchez | 0.0 | Christian Koss | None | True | 0.2 | 0.18 | 0.13 | -0.0 | 0.04 | playing time / injury |
| 2026-09-21 | swap | Lazaro Montes | 0.0 | Max Muncy | None | False | -0.25 | -0.25 | 0.23 | -0.0 | 0.39 | playing time (more than projected) |

## Q1 TW stand-alone drops

| date | player | side | est_ros_lost | realized_lost |
|---|---|---|---|---|
| 2026-09-20 | Felix Bautista | pitching | 0.03 | -0.22 |
| 2026-09-14 | Donovan Walton | batting | 0.15 | 0.62 |
| 2026-09-07 | Walking Cabrera | batting | 0.0 | 0.0 |
| 2026-09-07 | Rafael Flores | batting | 0.06 | 1.44 |
| 2026-09-05 | Denzel Clarke | batting | 0.15 | 0.08 |
| 2026-08-24 | Justin Martinez | pitching | 0.34 | 1.46 |
| 2026-08-24 | A.J. Smith-Shawver | pitching | 0.12 | -0.28 |
| 2026-08-14 | Hector Rodriguez | batting | 0.05 | 2.26 |
| 2026-08-10 | Tyrone Taylor | batting | 0.55 | 2.27 |
| 2026-08-03 | Javier Baez | batting | 0.35 | 0.56 |
| 2026-07-27 | Gage Jump | pitching | 1.61 | 0.27 |
| 2026-07-20 | Jacob Webb | pitching | 1.0 | 2.18 |
| 2026-06-29 | Nate Lowe | batting | 1.21 | 3.68 |
| 2026-06-29 | Ronny Mauricio | batting | 1.6 | 0.88 |
| 2026-06-29 | Tyler Rogers | pitching | 1.4 | 1.9 |
| 2026-06-22 | Yohendrick Pinango | batting | 0.01 | 0.07 |
| 2026-05-27 | Jose Berrios | pitching | 3.13 | 0.0 |
| 2026-05-26 | Bryce Eldridge | batting | 2.79 | 7.81 |
| 2026-05-18 | Abner Uribe | pitching | 4.97 | 4.13 |
| 2026-05-11 | Sean Murphy | batting | 3.81 | 0.85 |
| 2026-05-04 | Gabriel Moreno | batting | 5.57 | 11.79 |
| 2026-05-04 | Jared Triolo | batting | 3.05 | 4.48 |
| 2026-05-04 | Gary Sanchez | batting | 2.45 | 2.65 |

## Q1 TW trades

| date | received | gave | est_default_delta | est_ros_delta | realized_delta | realized_pts_delta | proj_marginal_pts |
|---|---|---|---|---|---|---|---|
| 2026-05-04 | Marcell Ozuna | (units/none) | 6.69 | 5.94 | 1.45 | 5.0 |  |
| 2026-06-03 | Randy Vasquez, Byron Buxton | Chase Burns, Jesus Sanchez | 1.47 | 1.52 | -0.38 | 0.5 | -1.0 |
| 2026-06-04 | Pete Alonso | Vladimir Guerrero Jr. | -1.03 | -1.4 | 7.65 | 10.0 | -2.0 |
| 2026-06-14 | Sal Stewart | Ryan Waldschmidt, Ranger Suarez, Logan Henderson | -1.49 | 0.63 | -3.76 | -4.0 | 7.0 |
| 2026-06-28 | Seiya Suzuki, Tyler Rogers | Bryan Baker | 5.26 | 4.91 | 3.9 | 6.5 | -1.5 |
| 2026-07-09 | Esmerlyn Valdez, Nolan McLean | Gage Jump, Shane Drohan | 1.95 | 1.26 | 6.27 | 7.0 | 3.0 |
| 2026-07-10 | Matt Olson, Bailey Ober | Ernie Clement, Tarik Skubal | -2.75 | -1.94 | -2.63 | -3.0 | -2.0 |
| 2026-07-25 | Luis Lara, Cristopher Sanchez | Matt Olson, Martin Perez | -0.87 | -1.91 | 0.56 | 2.0 | 2.0 |
| 2026-08-31 | Yoendrys Gomez | Casey Mize | -0.46 | -0.25 | 1.14 | 2.5 | -1.0 |

## Q1 largest over-estimates (tool liked it more than reality)

| date | player_in | player_out | est_ros_delta | realized_delta | miss_cause_in | err |
|---|---|---|---|---|---|---|
| 2026-04-13 | J.T. Realmuto | Gabriel Moreno | 0.13 | -7.2 | performance (rates) | 7.33 |
| 2026-07-06 | Reynaldo Lopez | Javier Assad | 1.51 | -1.99 | playing time / injury | 3.5 |
| 2026-07-06 | Brandon Sproat | Elvis Alvarado | 0.38 | -2.9 | playing time / injury | 3.28 |
| 2026-08-17 | Kodai Senga | Hayden Wesneski | 0.53 | -1.91 | closer role change | 2.44 |
| 2026-08-10 | Matt McLain | Luis Lara | 2.22 | 0.08 | performance (rates) | 2.14 |
| 2026-04-06 | Reynaldo Lopez | Taylor Rogers | 0.62 | -1.2 | performance (rates) | 1.82 |
| 2026-07-27 | Brady Singer | Reynaldo Lopez | -0.19 | -1.63 | performance (rates) | 1.44 |
| 2026-08-24 | Eric Lauer | Kodai Senga | -0.34 | -1.48 | performance (rates) | 1.14 |

## Q1 largest under-estimates

| date | player_in | player_out | est_ros_delta | realized_delta | miss_cause_in | err |
|---|---|---|---|---|---|---|
| 2026-04-20 | Casey Schmitt | TJ Friedl | -5.53 | 7.0 | performance (rates) | -12.53 |
| 2026-04-13 | Eduardo Rodriguez | Michael Burrows | -0.71 | 8.5 | performance (rates) | -9.2 |
| 2026-04-27 | Louie Varland | Aaron Nola | -2.9 | 5.78 | closer role change | -8.68 |
| 2026-04-13 | Bryan Baker | Shane Baz | -2.18 | 6.17 | closer role change | -8.35 |
| 2026-04-20 | Abner Uribe | Ryan Walker | -0.95 | 5.72 | closer role change | -6.67 |
| 2026-04-27 | Dalton Rushing | Matt Wallner | -3.91 | 2.22 | performance (rates) | -6.13 |
| 2026-05-04 | Martin Perez | Casey Mize | -3.9 | 1.97 | playing time (more than projected) | -5.87 |
| 2026-05-25 | Gabriel Moreno | Dalton Rushing | 2.91 | 8.24 | performance (rates) | -5.33 |

## Q1 miss causes (in-player, TW swaps)

| miss_cause_in | n | mean_abs_err |
|---|---|---|
| closer role change | 4 | 6.53 |
| performance (rates) | 32 | 2.16 |
| playing time (more than projected) | 19 | 2.21 |
| playing time / injury | 6 | 1.67 |

## Q1/Q2 manager vs tool on add/drop swaps

| sample | swaps_scored | manager_right | tool_agreed_with_manager | manager_right_when_tool_agreed | manager_right_when_tool_disagreed | n_tool_disagreed |
|---|---|---|---|---|---|---|
| Trade Winds swaps | 49 | 0.612 | 0.306 | 0.533 | 0.647 | 34 |
| all teams swaps | 120 | 0.608 | 0.317 | 0.632 | 0.598 | 82 |
| other 11 teams swaps | 71 | 0.606 | 0.324 | 0.696 | 0.562 | 48 |

## Q2 where the swap skill is lost: added vs dropped player

| sample | predictor | n | spearman | p_value | pearson | mae_sgp |
|---|---|---|---|---|---|---|
| swaps: added player | est_ros_in | 145 | 0.372 | 0.0 | 0.42 | 1.72 |
| swaps: added player | ytd_pace_in | 145 | 0.337 | 0.0 | 0.389 | 2.21 |
| swaps: dropped player | est_ros_out | 144 | 0.401 | 0.0 | 0.615 | 1.58 |
| swaps: dropped player | ytd_pace_out | 145 | 0.253 | 0.002 | 0.379 | 1.86 |

## Q2 dropped players by miss cause

| miss_cause_out | n | mean_est_ros_out | mean_realized_out |
|---|---|---|---|
| closer role change | 7 | 4.43 | 2.38 |
| not in projections | 1 |  | 0.22 |
| performance (rates) | 85 | 2.33 | 2.16 |
| playing time (more than projected) | 20 | 0.6 | 1.07 |
| playing time / injury | 32 | 3.0 | 0.2 |

## Q2 coverage

| adds | found_in_default_projection | found_in_ros_projection | added_players_with_no_mlb_stats_after_add | mean_realized_sgp_added | mean_realized_sgp_when_missing_from_default |
|---|---|---|---|---|---|
| 374 | 0.9 | 1.0 | 11 | 2.49 | 1.87 |

## Q2 correlation with realized ROS SGP

| sample | predictor | n | spearman | p_value | pearson | mae_sgp |
|---|---|---|---|---|---|---|
| all adds, added player | est_default_in | 336 | 0.408 | 0.0 | 0.433 | 1.96 |
| all adds, added player | est_ros_in | 372 | 0.404 | 0.0 | 0.437 | 1.89 |
| all adds, added player | ytd_pace_in | 374 | 0.359 | 0.0 | 0.302 | 2.65 |
| adds found in default projections | est_default_in | 336 | 0.408 | 0.0 | 0.433 | 1.96 |
| adds found in default projections | est_ros_in | 336 | 0.437 | 0.0 | 0.454 | 1.91 |
| adds found in default projections | ytd_pace_in | 336 | 0.367 | 0.0 | 0.307 | 2.73 |
| adds before Jun 1 | est_default_in | 163 | 0.156 | 0.047 | 0.211 | 2.91 |
| adds before Jun 1 | est_ros_in | 167 | 0.152 | 0.049 | 0.189 | 2.91 |
| adds before Jun 1 | ytd_pace_in | 169 | 0.165 | 0.032 | 0.14 | 4.44 |
| adds Jun 1 or later | est_default_in | 173 | 0.458 | 0.0 | 0.543 | 1.07 |
| adds Jun 1 or later | est_ros_in | 205 | 0.406 | 0.0 | 0.515 | 1.06 |
| adds Jun 1 or later | ytd_pace_in | 205 | 0.436 | 0.0 | 0.385 | 1.18 |
| swaps, in minus out | est_default_delta | 145 | 0.005 | 0.952 | 0.131 | 2.43 |
| swaps, in minus out | est_ros_delta | 145 | 0.054 | 0.522 | 0.148 | 2.31 |
| swaps, in minus out | ytd_delta | 145 | 0.194 | 0.02 | 0.195 | 2.83 |

## Q2 sign accuracy, league swaps

| sample | predictor | n | sign_hit_rate |
|---|---|---|---|
| league swaps | est_default_delta | 119 | 0.504 |
| league swaps | est_ros_delta | 120 | 0.475 |
| league swaps | ytd_delta | 120 | 0.558 |

## Q2 realized value by winning bid

| bid_bucket | n | mean_realized_sgp | mean_tool_ros_est |
|---|---|---|---|
| 0 | 154 | 2.25 | 2.14 |
| 1-2 | 115 | 2.52 | 2.19 |
| 3-5 | 54 | 2.2 | 2.42 |
| 6-10 | 27 | 3.38 | 3.67 |
| 11+ | 24 | 3.51 | 2.14 |

## Q3 summary (moves Jun 3 onward, all teams)

| sample | n | raw_band_matches_realized | marginal_band_matches_realized | raw_mae_pts | marginal_mae_pts | raw_spearman | marginal_spearman |
|---|---|---|---|---|---|---|---|
| all moves | 216 | 0.472 | 0.412 | 1.7 | 1.94 | 0.293 | 0.178 |
| disagreements | 80 | 0.45 | 0.288 | 1.52 | 1.76 | 0.219 | 0.017 |
| agreements | 136 | 0.485 | 0.485 | 1.8 | 2.04 | 0.314 | 0.236 |
| Trade Winds only | 60 | 0.317 | 0.383 | 1.92 | 2.41 | 0.121 | -0.011 |

## Q3 raw-SGP band vs marginal-points band

| raw \ marginal | neg | neutral | pos |
|---|---|---|---|
| neg | 16 | 17 | 3 |
| neutral | 14 | 59 | 18 |
| pos | 6 | 22 | 61 |

## Q3 disagreements

| date | team | kind | player_in | player_out | est_ros_delta | proj_marginal_pts | realized_pts_delta | raw_right | marg_right |
|---|---|---|---|---|---|---|---|---|---|
| 2026-06-03 | Gems | trade | Chase Burns, Jesus Sanchez | Randy Vasquez, Byron Buxton | -1.52 | 0.0 | 3.0 | False | False |
| 2026-06-03 | Trade Winds | trade | Randy Vasquez, Byron Buxton | Chase Burns, Jesus Sanchez | 1.52 | -1.0 | 0.5 | True | False |
| 2026-06-07 | OGs | trade | Konnor Griffin | Ryan O'Hearn | 1.65 | -2.0 | -4.5 | False | True |
| 2026-06-08 | Big Reds Roids | swap | Alex Lange | Stephen Kolek | -0.1 | -0.5 | 0.5 | False | False |
| 2026-06-08 | Hanover Shoes | swap | Brandon Young | Kai-Wei Teng | -0.71 | 0.0 | 4.0 | False | False |
| 2026-06-08 | Stompers | swap | Luke Weaver | Steven Matz | -1.09 | 0.0 | 4.0 | False | False |
| 2026-06-08 | Stompers | swap | Jake Mangum | Jake Meyers | 0.47 | 0.5 | 2.0 | False | True |
| 2026-06-08 | Stompers | il_cover | Dylan Lee | None | 1.96 | 0.0 | 1.0 | True | False |
| 2026-06-14 | Hanover Shoes | trade | Ryan Waldschmidt, Ranger Suarez, Logan Henderson | Sal Stewart | -0.63 | 2.0 | -0.0 | False | False |
| 2026-06-22 | Trade Winds | il_cover | Colt Keith | None | 4.64 | 0.0 | 5.0 | True | False |
| 2026-06-22 | Trade Winds | swap | Javier Assad | Randy Vasquez | -0.98 | 0.0 | -0.0 | False | True |
| 2026-06-28 | Trade Winds | trade | Seiya Suzuki, Tyler Rogers | Bryan Baker | 4.91 | -1.5 | 6.5 | True | False |
| 2026-06-29 | Hanover Shoes | swap | Caleb Kilian | Aaron Civale | -0.95 | 0.0 | -2.0 | True | False |
| 2026-07-06 | Lancers | il_cover | Michael Conforto | None | 1.5 | 0.0 | 3.0 | True | False |
| 2026-07-06 | Globetrotters | il_cover | Tyler Wells | None | 1.11 | 0.0 | 2.0 | True | False |
| 2026-07-06 | Big Reds Roids | il_cover | Victor Bericoto | None | 0.72 | 0.0 | 1.5 | True | False |
| 2026-07-06 | Boulders | swap | Esmerlyn Valdez | Austin Martin | 0.25 | 1.0 | 3.5 | False | True |
| 2026-07-09 | Boulders | trade | Gage Jump, Shane Drohan | Esmerlyn Valdez, Nolan McLean | -1.26 | 0.0 | 2.0 | False | False |
| 2026-07-10 | Big Reds Roids | trade | Ernie Clement, Tarik Skubal | Matt Olson, Bailey Ober | 1.94 | -1.0 | 2.0 | True | False |
| 2026-07-16 | Gems | add_only | Samad Taylor | None | 2.24 | 0.0 | 2.0 | True | False |
| 2026-07-16 | Gems | swap | Jake Cronenworth | Blaze Alexander | 0.51 | -2.0 | 5.0 | True | False |
| 2026-07-16 | Stompers | swap | Garrett Whitlock | J.T. Ginn | -0.27 | 2.0 | 2.0 | False | True |
| 2026-07-16 | Stompers | swap | Grant Holmes | Walker Buehler | 0.2 | 1.0 | -0.0 | True | False |
| 2026-07-16 | Stompers | swap | Brewer Hicklen | Leody Taveras | -1.49 | 0.0 | -3.0 | True | False |
| 2026-07-20 | Trade Winds | swap | Jacob Webb | Martin Perez | -0.28 | 2.0 | 0.5 | False | True |
| 2026-07-23 | Globetrotters | trade | Kenley Jansen | Logan Webb | -1.28 | 0.0 | 0.5 | False | False |
| 2026-07-25 | Trade Winds | trade | Luis Lara, Cristopher Sanchez | Matt Olson, Martin Perez | -1.91 | 2.0 | 2.0 | False | True |
| 2026-07-25 | Globetrotters | trade | Matt Olson, Martin Perez | Luis Lara, Cristopher Sanchez | 1.91 | 0.0 | 0.5 | True | False |
| 2026-07-27 | Stompers | swap | Hogan Harris | Luke Weaver | -0.14 | -1.0 | -0.0 | True | False |
| 2026-07-27 | Trade Winds | swap | Brady Singer | Reynaldo Lopez | -0.19 | -3.0 | -1.0 | False | True |
| 2026-07-27 | Bombers | il_cover | Robert Gasser | None | 0.88 | -0.5 | 5.0 | True | False |
| 2026-07-27 | Trade Winds | swap | Tyler Tolbert | Jacob Gonzalez | -0.22 | -1.0 | 2.0 | False | False |
| 2026-08-03 | Trade Winds | swap | Erik Miller | Brady Singer | -0.52 | 1.0 | 3.5 | False | True |
| 2026-08-03 | Hanover Shoes | swap | Sean Manaea | Andrew Kittredge | 0.89 | 0.0 | -1.5 | False | False |
| 2026-08-03 | Boulders | il_cover | Ryan Waldschmidt | None | 0.66 | 0.0 | 1.0 | True | False |
| 2026-08-03 | Boulders | il_cover | Pedro Ramirez | None | 0.65 | 0.0 | 1.5 | True | False |
| 2026-08-03 | Bombers | il_cover | Masataka Yoshida | None | 1.55 | 0.0 | -0.0 | False | True |
| 2026-08-05 | Bombers | trade | Kevin Gausman | Emilio Pagan | 0.39 | 1.0 | -4.0 | False | False |
| 2026-08-10 | Stompers | swap | Jared Young | Dane Myers | 0.54 | 0.0 | -0.0 | False | True |
| 2026-08-10 | Stompers | swap | Richard Palacios | Mike Yastrzemski | -0.66 | 0.0 | 2.0 | False | False |
| 2026-08-10 | Globetrotters | swap | Luke Weaver | Tyler Wells | 0.35 | 1.0 | -1.0 | False | False |
| 2026-08-10 | Trade Winds | swap | Dylan Smith | Erik Miller | -0.35 | -1.0 | -0.5 | False | True |
| 2026-08-10 | Stompers | swap | Jackson Jobe | Hogan Harris | -0.79 | 0.0 | -0.0 | False | True |
| 2026-08-10 | Gems | swap | Jose Soriano | Andrew Abbott | 0.42 | 1.0 | 1.5 | False | True |
| 2026-08-17 | Lancers | il_cover | Drew Gilbert | None | 0.58 | 0.0 | 1.5 | True | False |
| 2026-08-17 | Lancers | add_only | Joseph Ortiz | None | 1.21 | 0.0 | 2.0 | True | False |
| 2026-08-17 | Gems | swap | Luis Campusano | Tyler Soderstrom | -1.41 | 0.0 | -0.0 | False | True |
| 2026-08-17 | Gems | swap | Andruw Monasterio | Dansby Swanson | -1.71 | 0.0 | -0.0 | False | True |
| 2026-08-17 | Globetrotters | add_only | Walker Buehler | None | 0.85 | 0.0 | 1.0 | True | False |
| 2026-08-17 | Trade Winds | add_only | Justin Martinez | None | 0.4 | 1.0 | 2.5 | False | True |
| 2026-08-24 | Trade Winds | swap | Eric Lauer | Kodai Senga | -0.34 | -1.0 | -3.5 | False | True |
| 2026-08-24 | Stompers | swap | Carson Whisenhunt | Mitch Bratt | 0.13 | -0.5 | -0.0 | True | False |
| 2026-08-24 | Globetrotters | il_cover | Walker Buehler | None | 0.7 | 0.0 | 1.0 | True | False |
| 2026-08-24 | Bombers | il_cover | Ildemaro Vargas | None | 0.72 | 0.0 | -1.0 | False | False |
| 2026-08-24 | Stompers | il_cover | Zach Thornton | None | 0.2 | -0.5 | -0.0 | True | False |
| 2026-08-24 | Globetrotters | il_cover | Jose Caballero | None | 1.85 | 0.0 | 1.0 | True | False |
| 2026-08-31 | Lancers | il_cover | Lars Nootbaar | None | 1.22 | 0.0 | 1.0 | True | False |
| 2026-08-31 | Trade Winds | trade | Yoendrys Gomez | Casey Mize | -0.25 | -1.0 | 2.5 | False | False |
| 2026-08-31 | Trade Winds | swap | Tyler Tolbert | Daulton Varsho | -1.13 | 0.0 | -1.0 | True | False |
| 2026-08-31 | Trade Winds | swap | Freddy Peralta | Hogan Harris | 0.65 | 0.0 | 1.5 | True | False |
| 2026-08-31 | Hanover Shoes | swap | Keider Montero | Sean Manaea | -0.5 | -1.0 | 1.0 | False | False |
| 2026-08-31 | Stompers | swap | Jared Triolo | Colt Keith | -0.7 | 0.0 | -0.0 | False | True |
| 2026-08-31 | Gems | swap | Sung-Mun Song | Jake Cronenworth | -0.76 | 0.0 | -1.5 | True | False |
| 2026-08-31 | Stompers | swap | Hector Rodriguez | Richard Palacios | -0.51 | 0.0 | -3.0 | True | False |
| 2026-08-31 | Stompers | trade | Casey Mize | Yoendrys Gomez | 0.25 | -0.5 | -0.0 | True | False |
| 2026-08-31 | Big Reds Roids | swap | Walker Jenkins | Marcus Semien | -0.66 | 0.0 | 2.0 | False | False |
| 2026-09-07 | Stompers | swap | Randy Vasquez | Zach Thornton | 0.16 | 1.0 | -0.0 | True | False |
| 2026-09-07 | Gems | il_cover | Cooper Pratt | None | 0.69 | 0.0 | 3.0 | True | False |
| 2026-09-07 | Globetrotters | il_cover | Mickey Gasper | None | 0.12 | 1.5 | 1.0 | False | True |
| 2026-09-07 | Stompers | swap | Ben Malgeri | Jared Triolo | -0.23 | -0.5 | 1.0 | False | False |
| 2026-09-07 | Trade Winds | swap | Andrew Kittredge | Steven Cruz | 0.14 | 1.0 | 0.5 | False | True |
| 2026-09-07 | Globetrotters | il_cover | Dustin Harris | None | 0.0 | 0.5 | 1.0 | False | True |
| 2026-09-07 | Trade Winds | swap | Nathan Lukes | Jac Caglianone | -0.46 | -1.0 | -0.0 | True | False |
| 2026-09-14 | Trade Winds | swap | Kodai Senga | Andrew Kittredge | 0.02 | 1.0 | -1.0 | False | False |
| 2026-09-14 | Trade Winds | il_cover | Yainer Diaz | None | 0.4 | 1.0 | 3.0 | False | True |
| 2026-09-14 | Trade Winds | swap | Max Muncy | Matt McLain | -0.08 | -2.0 | 0.5 | False | False |
| 2026-09-14 | Trade Winds | swap | Garrett Whitlock | Andrew Painter | 0.13 | 1.0 | -1.0 | False | False |
| 2026-09-14 | Stompers | swap | Richard Palacios | Ben Malgeri | 0.17 | 1.0 | -0.0 | True | False |
| 2026-09-14 | Boulders | il_cover | Brandon Marsh | None | 0.71 | 0.0 | 0.5 | True | False |
| 2026-09-21 | Bombers | swap | Jake Cronenworth | Osleivis Basabe | 0.25 | 0.5 | -1.0 | False | False |

## Q4 MLB-wide saves

| total_saves | share_by_preseason_closers | n_preseason_closers | n_pitchers_with_save |
|---|---|---|---|
| 1248 | 0.369 | 27 | 251 |

## Q4 opening-day roster rebuild check vs CBS draft HTML

| team | html_players | rebuilt_players | overlap |
|---|---|---|---|
| Trade Winds | 23 | 24 | 22 |
| Hanover Shoes | 23 | 23 | 23 |
| Globetrotters | 23 | 23 | 23 |
| Bombers | 23 | 23 | 23 |
| Boulders | 23 | 24 | 23 |
| Lancers | 23 | 23 | 23 |
| Legacy | 22 | 23 | 0 |

## Q4 fantasy team save sources

| team | saves_attributed | cbs_final_sv | from_preseason_closers | from_non_closers | pct_non_closers | from_drafted | from_in_season_pickups |
|---|---|---|---|---|---|---|---|
| Stompers | 104 | 104.0 | 74 | 30 | 0.288 | 78 | 26 |
| Big Reds Roids | 71 | 71.0 | 38 | 33 | 0.465 | 38 | 33 |
| Legacy | 71 | 64.0 | 41 | 30 | 0.423 | 30 | 41 |
| Trade Winds | 63 | 62.0 | 3 | 60 | 0.952 | 1 | 62 |
| Boulders | 61 | 61.0 | 60 | 1 | 0.016 | 60 | 1 |
| Hanover Shoes | 43 | 43.0 | 35 | 8 | 0.186 | 36 | 7 |
| Lancers | 44 | 43.0 | 42 | 2 | 0.045 | 44 | 0 |
| OGs | 41 | 41.0 | 24 | 17 | 0.415 | 24 | 17 |
| Bombers | 39 | 39.0 | 15 | 24 | 0.615 | 15 | 24 |
| Globetrotters | 42 | 39.0 | 35 | 7 | 0.167 | 24 | 18 |
| Gems | 1 | 6.0 | 0 | 1 | 1.0 | 0 | 1 |
| Yankees | 5 | 5.0 | 0 | 5 | 1.0 | 4 | 1 |

## Q4 depth chart (Jul 3 snapshot) vs saves Jul 4 onward: summary

| teams | listed_closer_led_team_in_saves | top_saver_was_listed_in_top3 | mean_listed_closer_share | first_in_line_with_5plus_sv | mean_first_in_line_sv | mean_second_in_line_sv | mean_listed_closer_sv |
|---|---|---|---|---|---|---|---|
| 30 | 23 | 26 | 0.547 | 3 | 1.9 | 1.0 | 11.0 |

## Q4 depth chart detail

| mlb_team | committee | listed_closer | first_in_line | team_sv_after | closer_sv_after | first_sv_after | second_sv_after | closer_share | listed_closer_led | top_saver_after | top_saver_sv | top_saver_listed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BAL | False | Tyler Wells | Andrew Kittredge | 27 | 3 | 10 | 2 | 0.111 | False | andrew kittredge | 10 | True |
| BOS | False | Aroldis Chapman | Garrett Whitlock | 27 | 18 | 3 | 0 | 0.667 | True | aroldis chapman | 18 | True |
| NYY | False | David Bednar | Fernando Cruz | 24 | 18 | 1 | 0 | 0.75 | True | david bednar | 18 | True |
| TBR | False | Bryan Baker | Kevin Kelly | 23 | 18 | 0 | 0 | 0.783 | True | bryan baker | 18 | True |
| TOR | False | Louis Varland | Tyler Rogers | 23 | 17 | 2 | 0 | 0.739 | True | louis varland | 17 | True |
| CHW | True | Grant Taylor | Bryan Hudson | 17 | 8 | 5 | 0 | 0.471 | True | grant taylor | 8 | True |
| CLE | False | Cade Smith | Hunter Gaddis | 17 | 15 | 0 | 1 | 0.882 | True | cade smith | 15 | True |
| DET | True | Keider Montero | Kenley Jansen | 17 | 1 | 13 | 1 | 0.059 | False | kenley jansen | 13 | True |
| KCR | False | Alex Lange | Daniel Lynch IV | 16 | 3 | 0 | 1 | 0.188 | False | steven cruz | 8 | False |
| MIN | False | Yoendrys Gómez | Andrew Morris | 21 | 13 | 3 | 0 | 0.619 | True | yoendrys gomez | 13 | True |
| ATH | True | Hogan Harris | Elvis Alvarado | 15 | 11 | 4 | 0 | 0.733 | True | hogan harris | 11 | True |
| HOU | False | Josh Hader | Bryan King | 23 | 18 | 0 | 4 | 0.783 | True | josh hader | 18 | True |
| LAA | True | Kirby Yates | Sam Bachman | 15 | 1 | 0 | 2 | 0.067 | False | ben joyce | 5 | False |
| SEA | False | Andrés Muñoz | Eduard Bazardo | 13 | 12 | 1 | 0 | 0.923 | True | andres munoz | 12 | True |
| TEX | False | Jacob Latz | Jakob Junis | 14 | 12 | 1 | 0 | 0.857 | True | jacob latz | 12 | True |
| ATL | False | Raisel Iglesias | Didier Fuentes | 24 | 17 | 2 | 0 | 0.708 | True | raisel iglesias | 17 | True |
| MIA | False | Pete Fairbanks | Michael Petersen | 13 | 7 | 0 | 0 | 0.538 | True | pete fairbanks | 7 | True |
| NYM | False | Devin Williams | Luke Weaver | 17 | 4 | 1 | 0 | 0.235 | False | kodai senga | 8 | False |
| PHI | False | Jhoan Duran | Orion Kerkering | 16 | 12 | 1 | 0 | 0.75 | True | jhoan duran | 12 | True |
| WSN | True | Clayton Beeter | Justin Lawrence | 15 | 6 | 0 | 0 | 0.4 | True | clayton beeter | 6 | True |
| CHC | True | Jacob Webb | Caleb Thielbar | 21 | 7 | 1 | 2 | 0.333 | True | jacob webb | 7 | True |
| CIN | False | Emilio Pagán | Brock Burke | 22 | 19 | 1 | 0 | 0.864 | True | emilio pagan | 19 | True |
| MIL | False | Trevor Megill | Abner Uribe | 28 | 18 | 1 | 4 | 0.643 | True | trevor megill | 18 | True |
| PIT | True | Mason Montgomery | Yohan Ramírez | 24 | 18 | 1 | 5 | 0.75 | True | mason montgomery | 18 | True |
| STL | False | Riley O’Brien | JoJo Romero | 20 | 17 | 0 | 2 | 0.85 | True | riley obrien | 17 | True |
| ARI | False | Paul Sewald | Kevin Ginkel | 16 | 5 | 3 | 4 | 0.312 | True | paul sewald | 5 | True |
| COL | True | Jimmy Herget | Brennan Bernardino | 13 | 0 | 1 | 0 | 0.0 | False | jordan romano | 11 | False |
| LAD | False | Tanner Scott | Alex Vesia | 23 | 13 | 0 | 1 | 0.565 | True | tanner scott | 13 | True |
| SDP | False | Mason Miller | Adrian Morejona | 23 | 17 | 0 | 0 | 0.739 | True | mason miller | 17 | True |
| SFG | False | Caleb Kilian | Dylan Smith | 13 | 1 | 3 | 2 | 0.077 | False | dylan smith | 3 | True |

## IL panel model, out of sample on 2026

| players | auc_2026 | auc_cv_2023_2025 | obs_il_rate | mean_pred | brier | brier_base_rate_only |
|---|---|---|---|---|---|---|
| 1054 | 0.586 | 0.6045 | 0.435 | 0.419 | 0.2411 | 0.2457 |

## IL panel calibration by predicted quintile, 2026

| quintile | n | mean_pred | obs_rate |
|---|---|---|---|
| 0 | 211 | 0.334 | 0.341 |
| 1 | 211 | 0.356 | 0.365 |
| 2 | 210 | 0.39 | 0.495 |
| 3 | 211 | 0.449 | 0.445 |
| 4 | 211 | 0.565 | 0.526 |

