# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee
"""The Processing tool: two polygon layers in, comparable zones out."""
import html

from qgis.core import (Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature,
                       QgsFeatureSink, QgsField, QgsFields, QgsGeometry, QgsProcessing,
                       QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean,
                       QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource,
                       QgsProcessingParameterField, QgsProcessingParameterFileDestination,
                       QgsProcessingParameterNumber, QgsRectangle, QgsWkbTypes)
from qgis.PyQt.QtCore import QMetaType

from .zones import Limits, Linker, Zone

SENSITIVE_PP = 5.0
COVERED = 0.5  # a unit that no rule links joins its largest overlap only if the other date covers half of it
TEXT, REAL, WHOLE = QMetaType.Type.QString, QMetaType.Type.Double, QMetaType.Type.Int
LOCAL = ("tmerc", "utm", "lcc", "aea", "laea")  # projections that keep areas close to true near their centre
KINDS = {"same": "one to one", "split": "split", "merged": "merged", "mixed": "redrawn",
         "unmatched": "no counterpart"}

HELP = """<p>Compares areas whose boundaries changed between two dates. Units that cover the same ground are
grouped into <b>comparable zones</b>, and your values are added up per zone. Nothing is split by area, so the
totals stay as they were. A zone with a unit that has no number is left empty.</p>
<p><b>What you need:</b> one polygon layer per date, with the numbers to compare (for example population) as
fields. Fields with the same name in both layers are compared; others are only added up. If you choose one field per layer, those two are
compared whatever their names.</p>
<p><b>How units are linked:</b> two units belong together when their overlap is at least the given share of the
smaller unit, or when a thick piece of land is shared: after a strip is taken off all round, enough is left.
Boundaries that were only drawn again overlap in thin strips and are left alone. With the default strip of 60 m only
pieces wider than 120 m count as thick, so for small units (under about 600 m across) the share alone decides. A unit
that no rule links joins its largest overlap, or stays without a counterpart if the other date covers less than half
of it.</p>
<p><b>Check the result:</b> the report lists how many zones other thresholds would give, and the field
<i>sensitive</i> marks zones whose rate of change moves by 5 points or more when the rule is half as strict.
Read both rates there. The defaults were set with small Korean districts (2015 and 2025). For other data, start
from the table in the report: if the largest zone stays small at a lower share, use the lower share. For US census tracts
of 2010 and 2020 in Minnesota, 2 % worked well.</p>
<p><b>Limits:</b> a small piece of land can hold many people. If its overlap is under the threshold it is ignored,
and area alone cannot show that. Grouping units over time is an established method; IPUMS International, tongfen
(R) and geobr do it too.</p>"""


class Unit:
    __slots__ = ("code", "geom", "values")

    def __init__(self, code, geom, values):
        self.code, self.geom, self.values = code, geom, values


def number(v):
    """Attribute to float; NULL and text that is not a number are None."""
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def total(units, k):
    values = [u.values[k] for u in units]
    return None if not values or any(v is None for v in values) else sum(values)


def rate(before, after):
    return None if before is None or after is None or before == 0 else 100 * (after / before - 1)


def field_pairs(before, after):
    """[(index before, index after, name)] of the fields to compare."""
    if len(before) == 1 and len(after) == 1:
        return [(0, 0, before[0] if before == after else f"{before[0]}_{after[0]}")]
    return [(i, after.index(n), n) for i, n in enumerate(before) if n in after]


def polygons(g):
    """The polygon parts of a geometry; None if nothing with an area is left."""
    if not g.isGeosValid():
        g = g.makeValid()
    if g.wkbType() not in (QgsWkbTypes.Type.Polygon, QgsWkbTypes.Type.MultiPolygon):
        parts = [p for p in g.asGeometryCollection() if p.type() == Qgis.GeometryType.Polygon]
        g = QgsGeometry.unaryUnion(parts) if parts else QgsGeometry()
    return None if g.isNull() or g.area() <= 0 else g


def metric_crs(source_a, source_b, context):
    """The CRS of the later layer if it is in metres, else an equal-area one around both layers."""
    crs = source_b.sourceCrs()
    if crs.mapUnits() == Qgis.DistanceUnit.Meters and crs.projectionAcronym() in LOCAL:
        return crs
    wgs = QgsCoordinateReferenceSystem("EPSG:4326")
    box = QgsRectangle()
    for s in (source_a, source_b):
        box.combineExtentWith(QgsCoordinateTransform(s.sourceCrs(), wgs, context.transformContext())
                              .transformBoundingBox(s.sourceExtent()))
    if box.width() > 180:
        raise QgsProcessingException(
            "The layers span more than half the globe or cross the 180° meridian. Save the later layer in a "
            "local coordinate system in metres (for example the UTM zone of the area) and run again.")
    c = box.center()
    return QgsCoordinateReferenceSystem.fromProj(
        f"+proj=laea +lat_0={c.y():.4f} +lon_0={c.x():.4f} +datum=WGS84 +units=m +no_defs")


class ComparableZonesAlgorithm(QgsProcessingAlgorithm):
    BEFORE, AFTER, B_ID, A_ID, B_FIELDS, A_FIELDS = "BEFORE", "AFTER", "BEFORE_ID", "AFTER_ID", "BEFORE_FIELDS", "AFTER_FIELDS"
    SHARE, CORE_M, CORE, CHECK = "SHARE", "STRIP", "CORE", "CHECK"
    ZONES, LOOKUP, REPORT = "ZONES", "LOOKUP", "REPORT"

    def name(self):
        return "comparablezones"

    def displayName(self):
        return "Comparable zones"

    def shortDescription(self):
        return "Group units of two dates that cover the same ground, and compare their values"

    def shortHelpString(self):
        return HELP.replace("\n", " ")  # QGIS turns line breaks into paragraphs

    def createInstance(self):
        return ComparableZonesAlgorithm()

    def initAlgorithm(self, config=None):
        polygons = [QgsProcessing.SourceType.TypeVectorPolygon]
        numeric = Qgis.ProcessingFieldParameterDataType.Numeric
        for layer, uid, fields, when in ((self.BEFORE, self.B_ID, self.B_FIELDS, "earlier"),
                                         (self.AFTER, self.A_ID, self.A_FIELDS, "later")):
            self.addParameter(QgsProcessingParameterFeatureSource(layer, f"Units at the {when} date", polygons))
            self.addParameter(QgsProcessingParameterField(
                uid, f"Code or name of the unit ({when} date)", parentLayerParameterName=layer, optional=True))
            self.addParameter(QgsProcessingParameterField(
                fields, f"Numbers to add up ({when} date)", parentLayerParameterName=layer, type=numeric,
                allowMultiple=True, optional=True))
        real = Qgis.ProcessingNumberParameterType.Double
        self.addParameter(QgsProcessingParameterNumber(
            self.SHARE, "Link when the overlap is at least this share of the smaller unit (%)", real, 10, False, 0.1, 50))
        for p in (QgsProcessingParameterNumber(
                      self.CORE_M, "Thick overlap: strip to take off all round (m)", real, 60, False, 0),
                  QgsProcessingParameterNumber(
                      self.CORE, "Thick overlap: link when at least this share is left (%)", real, 2, False, 0.1, 50),
                  QgsProcessingParameterBoolean(self.CHECK, "Compare with other thresholds", True)):
            p.setFlags(p.flags() | Qgis.ProcessingParameterFlag.Advanced)
            self.addParameter(p)
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.ZONES, "Comparable zones", QgsProcessing.SourceType.TypeVectorPolygon))
        self.addParameter(QgsProcessingParameterFeatureSink(
            self.LOOKUP, "Lookup table (unit to zone)", QgsProcessing.SourceType.TypeVector))
        self.addParameter(QgsProcessingParameterFileDestination(self.REPORT, "Report", "HTML files (*.html)"))

    def _read(self, source, uid, fields, crs, context, feedback, when):
        tr = QgsCoordinateTransform(source.sourceCrs(), crs, context.transformContext())
        parts, order = {}, []
        for f in source.getFeatures():
            if feedback.isCanceled():
                return []
            code = str(f.id()) if not uid else str(f[uid]) if f[uid] is not None else ""
            g = QgsGeometry(f.geometry())
            g.transform(tr)
            g = polygons(g)
            if g is None:
                feedback.pushWarning(f"{when} date: unit '{code or f.id()}' has no usable shape and was skipped with its numbers.")
                continue
            if not code:
                raise QgsProcessingException(f"{when} date: a unit has an empty code. Fill the field '{uid}' or leave it out.")
            if code not in parts:
                order.append(code)
            parts.setdefault(code, []).append((g, [number(f[n]) for n in fields]))
        units, repeated = [], 0
        for code in order:
            rows = parts[code]
            if len(rows) == 1:
                units.append(Unit(code, *rows[0]))
                continue
            repeated += 1
            values = [None if any(r[1][k] is None for r in rows) else sum(r[1][k] for r in rows) for k in range(len(fields))]
            units.append(Unit(code, QgsGeometry.unaryUnion([r[0] for r in rows]), values))
        if repeated:
            feedback.pushWarning(f"{when} date: {repeated} codes appear more than once. Their shapes were joined and their "
                                 "numbers added. If the number was repeated on every part, it is now too high.")
        if not units:
            raise QgsProcessingException(f"The layer of the {when} date has no usable units.")
        return units

    def processAlgorithm(self, parameters, context, feedback):
        src = [self.parameterAsSource(parameters, k, context) for k in (self.BEFORE, self.AFTER)]
        for s, k in zip(src, (self.BEFORE, self.AFTER)):
            if s is None:
                raise QgsProcessingException(self.invalidSourceError(parameters, k))
            if not s.sourceCrs().isValid():
                raise QgsProcessingException("A layer has no coordinate system. Set it in the layer properties first.")
        uid = [self.parameterAsString(parameters, k, context) for k in (self.B_ID, self.A_ID)]
        fields = [self.parameterAsStrings(parameters, k, context) for k in (self.B_FIELDS, self.A_FIELDS)]
        pairs = field_pairs(*fields)
        alone = [n for i, n in enumerate(fields[0]) if i not in {p[0] for p in pairs}] \
            + [n for j, n in enumerate(fields[1]) if j not in {p[1] for p in pairs}]
        if fields[0] and fields[1] and not pairs:
            raise QgsProcessingException(
                "No field has the same name in both layers, so nothing can be compared. Choose one field per layer, "
                "or give the fields the same names.")
        if alone:
            feedback.pushWarning("Added up but not compared, because the other layer has no chosen field of that name: "
                                 + ", ".join(alone) + ".")
        limits = Limits(self.parameterAsDouble(parameters, self.SHARE, context) / 100,
                        self.parameterAsDouble(parameters, self.CORE, context) / 100)
        strip = self.parameterAsDouble(parameters, self.CORE_M, context)
        crs = metric_crs(*src, context)
        feedback.pushInfo(f"Areas are measured in {crs.authid() or crs.toProj()}.")
        units = [self._read(s, i, f, crs, context, feedback, w) for s, i, f, w in zip(src, uid, fields, ("earlier", "later"))]
        if feedback.isCanceled():
            return {}
        feedback.setProgress(15)

        linker = Linker(*units, limits, strip, COVERED)
        # Measure every overlap first: it takes nearly all the time, so the bar means something.
        for i in range(len(units[0])):
            if feedback.isCanceled():
                return {}
            linker.near(0, i)
            feedback.setProgress(15 + 45 * (i + 1) / len(units[0]))

        def group(rule, fallback=None):
            zones = linker.zones([u.code for u in units[1]], rule, feedback.isCanceled, fallback)
            seen = {u.code for z in zones for u in z.before}
            return zones + [Zone([u], [], u.geom, 0.0) for u in units[0] if u.code not in seen]

        zones = group(limits)
        wide = group(Limits(limits.share / 2, limits.core / 2))
        if feedback.isCanceled():
            return {}
        feedback.setProgress(75)
        around = {}
        for z in wide:
            for side, members in enumerate((z.before, z.after)):
                around.update({(side, u.code): z for u in members})
        out, used = QgsFields(), set()

        def add(name, kind):
            base, n = name, 2
            while name.lower() in used:
                name, n = f"{base}_{n}", n + 1
            used.add(name.lower())
            out.append(QgsField(name, kind))

        for name, kind in (("zone", WHOLE), ("kind", TEXT), ("n_before", WHOLE), ("n_after", WHOLE),
                           ("before", TEXT), ("after", TEXT)):
            add(name, kind)
        for prefix, names in zip("ba", fields):
            for n in names:
                add(f"{prefix}_{n}", REAL)
        for _, _, n in pairs:
            add(f"chg_{n}", REAL)
            add(f"wide_{n}", REAL)
        for name, kind in (("sensitive", WHOLE), ("ignored", REAL), ("area_km2", REAL)):
            add(name, kind)
        sink, zones_id = self.parameterAsSink(parameters, self.ZONES, context, out, QgsWkbTypes.Type.MultiPolygon, crs)
        look = QgsFields()
        for name, kind in (("date", TEXT), ("unit", TEXT), ("zone", WHOLE), ("kind", TEXT), ("sensitive", WHOLE)):
            look.append(QgsField(name, kind))
        table, lookup_id = self.parameterAsSink(parameters, self.LOOKUP, context, look, QgsWkbTypes.Type.NoGeometry)
        if sink is None or table is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, self.ZONES if sink is None else self.LOOKUP))

        fast, rows = QgsFeatureSink.Flag.FastInsert, []
        for number_, z in enumerate(zones, 1):
            first = (1, z.after[0].code) if z.after else (0, z.before[0].code)
            w = around[first]
            differs = (len(w.before), len(w.after)) != (len(z.before), len(z.after))
            changes, sensitive = [], differs and not pairs
            for i, j, _ in pairs:
                here = rate(total(z.before, i), total(z.after, j))
                there = rate(total(w.before, i), total(w.after, j))
                changes += [here, there]
                if differs and (here is None or there is None or abs(here - there) >= SENSITIVE_PP):
                    sensitive = True
            values = [total(z.before, k) for k in range(len(fields[0]))] + [total(z.after, k) for k in range(len(fields[1]))]
            f = QgsFeature(out)
            g = QgsGeometry(z.geom)
            g.convertToMultiType()
            f.setGeometry(g)
            f.setAttributes([number_, KINDS[z.kind], len(z.before), len(z.after),
                             ", ".join(u.code for u in z.before), ", ".join(u.code for u in z.after)]
                            + values + changes + [int(sensitive), round(100 * z.ignored, 3), z.geom.area() / 1e6])
            if not sink.addFeature(f, fast):
                raise QgsProcessingException(self.writeFeatureError(sink, parameters, self.ZONES))
            for when, members in (("before", z.before), ("after", z.after)):
                for u in members:
                    f = QgsFeature(look)
                    f.setAttributes([when, u.code, number_, KINDS[z.kind], int(sensitive)])
                    if not table.addFeature(f, fast):
                        raise QgsProcessingException(self.writeFeatureError(table, parameters, self.LOOKUP))
            rows.append((z, sensitive))
        del sink, table
        feedback.setProgress(85)

        other = []
        if self.parameterAsBool(parameters, self.CHECK, context):
            shares = sorted({0.02, 0.05, 0.1, 0.2, limits.share})
            for s in shares:
                if feedback.isCanceled():
                    return {}
                rule = Limits(s, limits.core)
                g = zones if s == limits.share else group(rule, rule)
                other.append((s, len(g), sum(z.kind == "same" for z in g), max(max(len(z.before), len(z.after)) for z in g)))
        report = self.parameterAsFileOutput(parameters, self.REPORT, context)
        checks = self._checks(units, zones, fields, feedback)
        with open(report, "w", encoding="utf-8") as fh:
            fh.write(self._report(src, units, rows, checks, other, limits, strip, crs))
        feedback.pushInfo(f"{len(zones)} zones from {len(units[0])} earlier and {len(units[1])} later units; "
                          f"{sum(s for _, s in rows)} sensitive.")
        return {self.ZONES: zones_id, self.LOOKUP: lookup_id, self.REPORT: report}

    @staticmethod
    def _checks(units, zones, fields, feedback):
        """[(date, field, sum of the units, sum of the zones, units without a number)]"""
        checks = []
        for side, when in enumerate(("before", "after")):
            for k, n in enumerate(fields[side]):
                given = [u.values[k] for u in units[side]]
                kept = [total(z.after if side else z.before, k) for z in zones]
                a, b = (sum(v for v in x if v is not None) for x in (given, kept))
                empty = sum(v is None for v in given)
                checks.append((when, n, a, b, empty))
                if empty:
                    feedback.pushWarning(f"{n} ({when}): {empty} units have no number; their zones are left empty.")
                elif abs(a - b) > 1e-6 * max(1, abs(a)):
                    feedback.pushWarning(f"The zones do not add up to the input for {n} ({when}).")
        return checks

    @staticmethod
    def _report(src, units, rows, checks, other, limits, strip, crs):
        def table(head, body):
            cell = "".join(f"<th>{html.escape(h)}</th>" for h in head)
            return f"<table><tr>{cell}</tr>" + "".join(
                "<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in body) + "</table>"

        kinds = [z.kind for z, _ in rows]
        big = sorted((z for z, _ in rows), key=lambda z: -max(len(z.before), len(z.after)))[:10]
        big = [z for z in big if max(len(z.before), len(z.after)) > 1]
        few = lambda us: ", ".join(u.code for u in us[:6]) + (f" and {len(us) - 6} more" if len(us) > 6 else "")  # noqa: E731
        out = ["<!DOCTYPE html><html lang='en'><meta charset='utf-8'><title>Comparable zones</title><style>"
               "body{font:15px/1.5 sans-serif;max-width:52em;margin:2em auto;padding:0 1em;color:#222;background:#fff}"
               "table{border-collapse:collapse;margin:.6em 0}td,th{border:1px solid #bbb;padding:.25em .6em;text-align:left}"
               "th{background:#eee}</style><h1>Comparable zones</h1>",
               f"<p>{html.escape(src[0].sourceName())} ({len(units[0])} units) and {html.escape(src[1].sourceName())} "
               f"({len(units[1])} units) give {len(rows)} zones. {sum(s for _, s in rows)} of them are sensitive to the rule.</p>",
               "<h2>What happened to the units</h2>",
               table(("Kind", "Zones"), [(v, kinds.count(k)) for k, v in KINDS.items()])]
        if checks:
            out += ["<h2>Totals</h2>", table(
                ("Date", "Field", "Units", "Zones", "Difference", "Units without a number"),
                [(w, n, f"{a:,.6g}" if abs(a) < 1000 else f"{a:,.0f}", f"{b:,.6g}" if abs(b) < 1000 else f"{b:,.0f}",
                  f"{b - a:,.6g}", e) for w, n, a, b, e in checks])]
        if other:
            out += ["<h2>Other thresholds</h2><p>If the largest zone grows quickly as the share goes down, thin strips along "
                    "redrawn boundaries are being taken for real changes.</p>",
                    table(("Share of the smaller unit", "Zones", "One to one", "Units in the largest zone"),
                          [(f"{100 * s:g} %" + (" (used)" if s == limits.share else ""), n, o, m) for s, n, o, m in other])]
        if big:
            out += ["<h2>Largest zones</h2>", table(("Before", "After", "Units before", "Units after"),
                                                    [(len(z.before), len(z.after), few(z.before), few(z.after)) for z in big])]
        out.append("<h2>Settings and limits</h2><p>" + html.escape(
            f"Linked when the overlap is at least {100 * limits.share:g} % of the smaller unit, or when at least "
            f"{100 * limits.core:g} % is left after taking {strip:g} m off all round. A unit that no rule links joins its "
            f"largest overlap if the other date covers at least half of it. Areas measured in {crs.authid() or crs.toProj()}. Sensitive: with half of both shares the rate "
            f"of change moves by {SENSITIVE_PP:g} points or more (without values to compare: the zone itself changes).") +
            "</p><p>A small piece of land can hold many people. An overlap under the threshold is ignored, and area alone "
            "cannot show how many people lived there.</p></html>")
        return "\n".join(out)
