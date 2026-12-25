# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee
"""Tests on made-up squares, run through Processing. No data files, no internet.

& "C:\\Program Files\\QGIS 4.4.0\\bin\\python-qgis.bat" tests\\test_algorithm.py
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from qgis.core import (QgsApplication, QgsFeature, QgsGeometry, QgsProcessingContext,  # noqa: E402
                       QgsProcessingFeedback, QgsProcessingUtils, QgsProject, QgsRectangle, QgsVectorLayer)

app = QgsApplication([], False)
app.initQgis()
from comparable_zones.algorithm import ComparableZonesAlgorithm, field_pairs, rate  # noqa: E402

NONE = object()


def layer(rows, field="pop", crs="EPSG:32648", scale=1.0, x0=500000, y0=1280000):
    """rows: (code, value, xmin, ymin, xmax, ymax) in units of `scale`"""
    lyr = QgsVectorLayer(f"Polygon?crs={crs}&field=code:string&field={field}:double", "units", "memory")
    for code, value, *box in rows:
        f = QgsFeature(lyr.fields())
        a, b, c, d = (v * scale for v in box)
        f.setGeometry(QgsGeometry.fromRect(QgsRectangle(x0 + a, y0 + b, x0 + c, y0 + d)))
        f.setAttributes([code, None if value is NONE else value])
        lyr.dataProvider().addFeature(f)
    lyr.updateExtents()
    return lyr


class Notes(QgsProcessingFeedback):
    def __init__(self):
        super().__init__(False)
        self.warnings = []

    def pushWarning(self, text):
        self.warnings.append(text)


def run(before, after, bf=("pop",), af=("pop",), **extra):
    """({zone key: attributes}, lookup rows, report text, warnings)"""
    context, notes = QgsProcessingContext(), Notes()
    context.setProject(QgsProject.instance())
    path = os.path.join(tempfile.mkdtemp(), "r.html")
    params = {"BEFORE": before, "AFTER": after, "BEFORE_ID": "code", "AFTER_ID": "code", "BEFORE_FIELDS": list(bf),
              "AFTER_FIELDS": list(af), "ZONES": "memory:", "LOOKUP": "memory:", "REPORT": path, **extra}
    alg = ComparableZonesAlgorithm()
    alg.initAlgorithm()
    res, ok = alg.run(params, context, notes)
    if not ok:
        raise RuntimeError("algorithm failed")
    zones = QgsProcessingUtils.mapLayerFromString(res["ZONES"], context)
    names = zones.fields().names()
    rows = {}
    for f in zones.getFeatures():
        rows[f["before"] + ">" + f["after"]] = dict(zip(names, f.attributes()), geom=QgsGeometry(f.geometry()))
    look = [tuple(f.attributes()) for f in QgsProcessingUtils.mapLayerFromString(res["LOOKUP"], context).getFeatures()]
    with open(path, encoding="utf-8") as fh:
        return rows, look, fh.read(), notes.warnings


class Tool(unittest.TestCase):
    OLD = [("A", 100, 0, 0, 1000, 1000), ("B", 200, 1000, 0, 2000, 1000)]

    def test_split_and_unchanged(self):
        new = [("A1", 30, 0, 0, 500, 1000), ("A2", 90, 500, 0, 1000, 1000), ("B", 100, 1000, 0, 2000, 1000)]
        rows, look, report, warnings = run(layer(self.OLD), layer(new))
        self.assertEqual({k: (r["kind"], r["b_pop"], r["a_pop"], round(r["chg_pop"])) for k, r in rows.items()},
                         {"A>A1, A2": ("split", 100, 120, 20), "B>B": ("one to one", 200, 100, -50)})
        self.assertAlmostEqual(rows["A>A1, A2"]["area_km2"], 1)
        self.assertEqual(sorted(r[:2] for r in look), [("after", "A1"), ("after", "A2"), ("after", "B"), ("before", "A"), ("before", "B")])
        self.assertIn("Other thresholds", report)
        self.assertEqual(warnings, [])

    def test_unit_that_vanished_keeps_its_value(self):
        rows, _, report, _ = run(layer(self.OLD), layer([("A", 50, 0, 0, 1000, 1000)]))
        self.assertEqual((rows["B>"]["kind"], rows["B>"]["b_pop"]), ("no counterpart", 200))
        self.assertAlmostEqual(rows["B>"]["area_km2"], 1)
        self.assertIn("<td>300</td><td>300</td><td>0</td>", report)

    def test_different_field_names(self):
        rows, *_ = run(layer(self.OLD, "p2015"), layer(self.OLD, "p2025"), ["p2015"], ["p2025"])
        self.assertEqual(rows["A>A"]["chg_p2015_p2025"], 0)

    def test_no_values_no_codes(self):
        rows, look, *_ = run(layer(self.OLD), layer(self.OLD), [], [], BEFORE_ID=None, AFTER_ID=None)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(look), 4)

    def test_missing_number_empties_the_zone(self):
        rows, _, _, warnings = run(layer([("A", NONE, 0, 0, 1000, 1000)]), layer([("A", 5, 0, 0, 1000, 1000)]))
        self.assertIsNone(rows["A>A"]["b_pop"])
        self.assertIsNone(rows["A>A"]["chg_pop"])
        self.assertIn("1 units have no number", warnings[0])

    def test_repeated_code_is_joined_with_a_warning(self):
        old = [("A", 10, 0, 0, 1000, 1000), ("A", 5, 3000, 0, 4000, 1000)]
        new = [("A", 15, 0, 0, 1000, 1000), ("C", 1, 3000, 0, 4000, 1000)]
        rows, _, _, warnings = run(layer(old), layer(new))
        self.assertEqual(rows["A>A, C"]["b_pop"], 15)
        self.assertIn("more than once", warnings[0])

    def test_sensitive(self):
        def pair(x, a, b):
            return layer([("A", a, 0, 0, x, 2000), ("B", b, x, 0, 4000, 2000)])
        rows, *_ = run(pair(2000, 100, 100), pair(2110, 200, 100))
        self.assertEqual([(r["sensitive"], round(r["chg_pop"]), round(r["wide_pop"])) for _, r in sorted(rows.items())],
                         [(1, 100, 50), (1, 0, 50)])
        rows, *_ = run(pair(2000, 100, 100), pair(2110, 200, 100), SHARE=5)
        self.assertEqual(len(rows), 1)

    def test_degrees_are_measured_in_metres(self):
        deg = dict(crs="EPSG:4326", scale=1 / 111320, x0=0, y0=60)  # at 60 N a degree of longitude is half as long
        rows, *_ = run(layer(self.OLD, **deg), layer(self.OLD, **deg))
        self.assertAlmostEqual(rows["A>A"]["area_km2"], 0.5, delta=0.01)

    def test_web_mercator_is_not_used_for_areas(self):
        big = dict(crs="EPSG:3857", x0=0, y0=8399737)  # 60 N: web mercator doubles lengths
        rows, *_ = run(layer(self.OLD, **big), layer(self.OLD, **big))
        self.assertAlmostEqual(rows["A>A"]["area_km2"], 0.25, delta=0.01)

    def test_layers_in_different_systems(self):
        from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform
        new = layer(self.OLD)
        old = QgsVectorLayer("Polygon?crs=EPSG:4326&field=code:string&field=pop:double", "old", "memory")
        tr = QgsCoordinateTransform(new.crs(), QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance())
        for f in new.getFeatures():
            g = QgsGeometry(f.geometry())
            g.transform(tr)
            f.setGeometry(g)
            old.dataProvider().addFeature(f)
        old.updateExtents()
        rows, *_ = run(old, new)
        self.assertEqual({k: r["kind"] for k, r in rows.items()}, {"A>A": "one to one", "B>B": "one to one"})

    def test_new_or_vanished_unit_is_not_joined_by_a_strip(self):
        more = self.OLD + [("C", 500, 1999, 0, 3000, 1000)]
        for before, after, key in ((self.OLD, more, ">C"), (more, self.OLD, "C>")):
            rows, *_ = run(layer(before), layer(after))
            self.assertEqual(rows[key]["kind"], "no counterpart")
            self.assertEqual(rows["B>B"]["chg_pop"], 0)

    def test_broken_shapes(self):
        old = layer(self.OLD)
        for code, wkt in (("spike", "POLYGON((502000 1280000,503000 1280000,503000 1281000,503000 1282000,503000 1281000,502000 1281000,502000 1280000))"),
                          ("line", "POLYGON((504000 1280000,505000 1280000,506000 1280000,504000 1280000))")):
            f = QgsFeature(old.fields())
            f.setGeometry(QgsGeometry.fromWkt(wkt))
            f.setAttributes([code, 7])
            old.dataProvider().addFeature(f)
        rows, _, _, warnings = run(old, layer(self.OLD))
        self.assertAlmostEqual(rows["spike>"]["area_km2"], 1)
        self.assertNotIn("line>", rows)
        self.assertIn("'line' has no usable shape", warnings[0])

    def test_unpaired_fields(self):
        def two(a, b):
            lyr = QgsVectorLayer(f"Polygon?crs=EPSG:32648&field=code:string&field={a}:double&field={b}:double", "u", "memory")
            f = QgsFeature(lyr.fields())
            f.setGeometry(QgsGeometry.fromRect(QgsRectangle(500000, 1280000, 501000, 1281000)))
            f.setAttributes(["A", 1, 2])
            lyr.dataProvider().addFeature(f)
            lyr.updateExtents()
            return lyr
        with self.assertRaises(RuntimeError):
            run(two("p15", "h15"), two("p25", "h25"), ["p15", "h15"], ["p25", "h25"])
        rows, _, _, warnings = run(two("pop", "hh"), two("pop", "x"), ["pop", "hh"], ["pop"])
        self.assertIn("chg_pop", rows["A>A"])
        self.assertIn("hh", warnings[0])

    def test_across_the_180_meridian_stops(self):
        wide = dict(crs="EPSG:4326", scale=1, x0=0, y0=0)
        far = [("W", 1, -179.9, 0, -179.8, 0.1), ("E", 1, 179.8, 0, 179.9, 0.1)]
        with self.assertRaises(RuntimeError):
            run(layer(far, **wide), layer(far, **wide))

    def test_equirectangular_metres_are_not_used_for_areas(self):
        flat = dict(crs="EPSG:4087", x0=0, y0=6679169)  # 60 N
        rows, *_ = run(layer(self.OLD, **flat), layer(self.OLD, **flat))
        self.assertAlmostEqual(rows["A>A"]["area_km2"], 0.5, delta=0.01)

    def test_other_thresholds_equal_a_run_with_that_threshold(self):
        old = [(f"S{k}", 100, k * 1000, 0, k * 1000 + 1000, 5000) for k in range(6)]
        new = [(f"S{k}", 90, k * 1000, 500, k * 1000 + 1000, 5000) for k in range(6)] + [("X", 60, 0, 0, 6000, 500)]
        report = run(layer(old), layer(new))[2]
        rows = run(layer(old), layer(new), SHARE=20)[0]
        self.assertIn(f"<td>20 %</td><td>{len(rows)}</td>", report)

    def test_totals_show_what_a_missing_number_costs(self):
        old = [("A", 100, 0, 0, 1000, 1000), ("B", NONE, 1000, 0, 2000, 1000), ("C", 7, 2000, 0, 3000, 1000)]
        new = [("AB", 9, 0, 0, 2000, 1000), ("C", 7, 2000, 0, 3000, 1000)]
        self.assertIn("<td>107</td><td>7</td><td>-100</td><td>1</td>", run(layer(old), layer(new))[2])

    def test_empty_code_stops(self):
        with self.assertRaises(RuntimeError):
            run(layer([("", 1, 0, 0, 1000, 1000)]), layer(self.OLD))


class Model(unittest.TestCase):
    def test_runs_inside_a_model(self):
        from qgis.core import (QgsProcessingModelAlgorithm, QgsProcessingModelChildAlgorithm,
                               QgsProcessingModelChildParameterSource, QgsProcessingModelOutput)
        from comparable_zones.plugin import Provider
        provider = Provider()
        QgsApplication.processingRegistry().addProvider(provider)
        project = QgsProject.instance()
        old, new = layer(Tool.OLD), layer(Tool.OLD)
        project.addMapLayers([old, new], False)
        child = QgsProcessingModelChildAlgorithm("comparablezones:comparablezones")
        child.setChildId("zones")
        for key, value in {"BEFORE": old.id(), "AFTER": new.id(), "BEFORE_ID": "code", "AFTER_ID": "code",
                           "BEFORE_FIELDS": ["pop"], "AFTER_FIELDS": ["pop"]}.items():
            child.addParameterSources(key, [QgsProcessingModelChildParameterSource.fromStaticValue(value)])
        out = QgsProcessingModelOutput("result", "result")
        out.setChildId("zones")
        out.setChildOutputName("ZONES")
        child.setModelOutputs({"result": out})
        model = QgsProcessingModelAlgorithm("m", "m")
        model.addChildAlgorithm(child)
        model.initAlgorithm()
        name = next(d.name() for d in model.destinationParameterDefinitions())
        context = QgsProcessingContext()
        context.setProject(project)
        res, ok = model.run({name: "memory:"}, context, Notes())
        self.assertTrue(ok)
        self.assertEqual(QgsProcessingUtils.mapLayerFromString(res[name], context).featureCount(), 2)
        project.removeAllMapLayers()
        QgsApplication.processingRegistry().removeProvider(provider)


class Small(unittest.TestCase):
    def test_pairs(self):
        self.assertEqual(field_pairs(["a", "b"], ["b", "c"]), [(1, 0, "b")])
        self.assertEqual(field_pairs(["a"], []), [])

    def test_rate(self):
        self.assertEqual((rate(0, 5), rate(None, 5), rate(50, 75)), (None, None, 50))


if __name__ == "__main__":
    unittest.main(verbosity=1)
