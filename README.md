# Comparable Zones

A QGIS plugin that compares census or administrative areas whose boundaries changed between two dates.

Units that were split, merged or redrawn are grouped until both dates cover roughly the same land. Your values are added up
per group. Nothing is split by area, so the totals stay as they were. (A group with a unit that has no number is left empty.)

Status: 0.1.0, first test version. Tested on QGIS 4.0.3 and 4.4.0. No extra packages, no internet.

## Use

1. Load one polygon layer per date, with the numbers to compare (for example population) as fields.
2. Open **Vector > Comparable Zones**. It is also in the Processing toolbox, so it works in models.
3. Choose the two layers, the code field and the number fields. Fields with the same name in both layers are compared;
   the others are only added up, and a warning names them.
   If you choose one field per layer, those two are compared whatever their names.
4. Run.

## Results

| Output | Content |
|---|---|
| Comparable zones | One polygon per zone: the units in it, the sums per date, the rate of change (`chg_`), the rate when grouped more widely (`wide_`), `sensitive`, and `ignored` (largest overlap left out, % of the smaller of the two units) |
| Lookup table | Every unit of both dates with its zone, to join other data |
| Report | Kinds of change, totals before and after grouping, the result under other thresholds, the largest zones, settings |

## How units are linked

Two units belong together when either is true:

- the overlap is at least 10 % of the smaller unit;
- after 60 m are taken off the overlap all round, at least 2 % of the smaller unit is left.

The second rule finds transfers of land in pieces wider than 120 m and passes over thin strips, which appear when an
unchanged boundary is drawn again. For small units (under about 600 m across) it hardly acts, and the 10 % rule decides.
A unit that no rule links joins its largest overlap, or stays without a counterpart if the other date covers less than half
of it. All three numbers can be changed.

The defaults were set with about 3,500 small Korean districts (읍면동, 2015 and 2025). **They may not suit other data.** Look
at "Other thresholds" in the report: if the largest zone grows quickly as the share goes down, thin strips are being taken
for real changes.

Example: the Minnesota tract files of 2010 and 2020 (TIGER/Line) fit each other closely. There a share of 2 % still gives
small zones (at most 7 tracts), while 10 % leaves out overlaps of up to 8 % of a tract. Use the lower share for such data.
With the Korean files 2 % would chain up to 66 districts together.

A zone is *sensitive* when its rate of change moves by 5 points or more once both shares are halved. Give both rates there.

## Limits

- Tested on two countries only: Korea (2015, 2025) and census tracts of Minnesota (2010, 2020). If the two files are drawn
  100 m or more apart, as older files can be, small units may be grouped wrongly.
- A small piece of land can hold many people. An overlap under the threshold is ignored, and area alone cannot show it.
- Zones are larger than the units, so detail is lost where much was redrawn.
- Two dates at a time.
- If one code appears on several features, their shapes are joined and their numbers added. A warning says so.

## Related work

Grouping units into areas that stay the same over time is an established method. This plugin brings it to QGIS without code.

- [IPUMS International](https://international.ipums.org/international/): harmonized geography for census microdata
- [tongfen](https://mountainmath.github.io/tongfen/) (R): common geographies for census data
- [geobr](https://github.com/ipea/geobr) (R, Python): comparable areas of Brazilian municipalities
  (`read_comparable_areas`; its README listed the function as temporarily suspended on 2026-12-24)

If you need estimates for the original units instead, use areal interpolation or ready-made series. For the United States,
[NHGIS](https://www.nhgis.org/) and the Longitudinal Tract Data Base (LTDB) publish census data adjusted to one set of
boundaries. That keeps the detail but rests on assumptions about how people are spread inside each unit.

## Test and build

```
& "C:\Program Files\QGIS 4.4.0\bin\python-qgis.bat" tests\test_algorithm.py
& "C:\Program Files\QGIS 4.4.0\bin\python-qgis.bat" scripts\build_zip.py
```

Licence: GPL-2.0-or-later.
