# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee
"""Comparable zones: group units of two dates that cover the same ground.

Country-neutral. A unit is any object with .code and .geom (QgsGeometry, metric CRS).
A zone is a connected group of linked units, so both dates cover the same land and
no value has to be split by area. Grouping units over time is an established idea
(IPUMS International, tongfen, geobr); nothing new is claimed here.

Two units are linked when they share a large part of the smaller one, or when the
shared land is thick. Boundaries that were only drawn again differ by thin strips;
land that really changed hands usually leaves something after a strip of CORE_M is
taken off all round. The default constants were set with the smallest administrative
units of Korea (읍면동) of 2015 and 2025; other data may need other values.
"""
from collections import namedtuple

from qgis.core import QgsFeature, QgsGeometry, QgsSpatialIndex

Limits = namedtuple("Limits", "share core")  # both as a share of the smaller unit
NORMAL = Limits(0.10, 0.02)
LOOSE = Limits(0.05, 0.01)   # a second, wider grouping that shows how far a result depends on the rule
CORE_M = 60.0
NOISE = 1e-4                 # overlaps below this share are only drawing noise


class Zone:
    def __init__(self, before, after, geom, ignored):
        self.before = before    # units of the first date
        self.after = after      # units of the second date
        self.geom = geom
        self.ignored = ignored  # largest overlap share that was not linked

    @property
    def kind(self):
        b, a = len(self.before), len(self.after)
        if not b or not a:
            return "unmatched"
        if a == 1:
            return "same" if b == 1 else "merged"
        return "split" if b == 1 else "mixed"


class Linker:
    """Overlaps of two sets of units. Keep one object to group twice without measuring twice."""

    def __init__(self, before, after, normal=NORMAL, core_m=CORE_M, covered=0.0):
        """`covered`: a unit that no rule links joins its largest overlap only if the other date
        covers this share of it. With 0 every unit that touches another gets a counterpart."""
        self.normal, self.core_m, self.covered = normal, core_m, covered
        self.units = (list(before), list(after))
        self.at = tuple({u.code: i for i, u in enumerate(s)} for s in self.units)
        self.index = []
        for side in self.units:
            index = QgsSpatialIndex()
            for i, u in enumerate(side):
                f = QgsFeature(i)
                f.setGeometry(u.geom)
                index.addFeature(f)
            self.index.append(index)
        self._pairs, self._cores, self._near = {}, {}, {}

    def _measure(self, i, j):
        """(overlap / smaller unit, overlap area) of before[i] and after[j]."""
        if (i, j) not in self._pairs:
            a, b = self.units[0][i].geom, self.units[1][j].geom
            part = a.intersection(b)
            small = min(a.area(), b.area())
            area = 0.0 if part.isNull() else part.area()
            self._pairs[i, j] = area / small if small > 0 else 0.0, area
        return self._pairs[i, j]

    def core(self, i, j):
        """What is left of the overlap without its outer strip, as a share of the smaller unit."""
        if (i, j) not in self._cores:
            a, b = self.units[0][i].geom, self.units[1][j].geom
            rest = a.intersection(b).buffer(-self.core_m, 4)
            self._cores[i, j] = 0.0 if rest.isNull() else rest.area() / min(a.area(), b.area())
        return self._cores[i, j]

    def near(self, side, i):
        """{j: (share, area)} for every unit of the other date that overlaps by more than noise."""
        if (side, i) not in self._near:
            box = self.units[side][i].geom.boundingBox()
            found = {j: self._measure(*((i, j) if side == 0 else (j, i))) for j in self.index[1 - side].intersects(box)}
            self._near[side, i] = {j: m for j, m in found.items() if m[0] > NOISE}
        return self._near[side, i]

    def passes(self, side, i, j, limits):
        share = self.near(side, i)[j][0]
        if share >= limits.share:
            return True
        # the core is never larger than the overlap, so it is measured only when it can decide
        return share >= limits.core and self.core(*((i, j) if side == 0 else (j, i))) >= limits.core

    def _only_choice(self, side, i, limits):
        """The largest overlap of a unit that no rule links to anything, else None.

        With `covered` set, a unit mostly on land that the other date does not have is new or
        gone. It touches its neighbours only by a strip and is left without a counterpart.
        """
        near = self.near(side, i)
        if not near or any(self.passes(side, i, j, limits) for j in near):
            return None
        if sum(m[1] for m in near.values()) < self.covered * self.units[side][i].geom.area():
            return None
        return max(near, key=lambda j: near[j][1])

    def links(self, side, i, limits, fallback=None):
        """`fallback`: the rule that decides which units are left alone and join their largest overlap."""
        fallback = fallback or self.normal
        near = self.near(side, i)
        linked = {j for j in near if self.passes(side, i, j, limits)}
        linked.update(j for j in near if j not in linked and (
            self._only_choice(side, i, fallback) == j or self._only_choice(1 - side, j, fallback) == i))
        return linked, max((m[0] for j, m in near.items() if j not in linked), default=0.0)

    def zones(self, seeds, limits=None, cancelled=lambda: False, fallback=None):
        """Zones that contain the `seeds` (codes of the second date).

        Links are followed outside the seeds, so a zone is always complete.
        """
        limits = limits or self.normal
        done, zones = set(), []
        for code in seeds:
            start = (1, self.at[1][code])
            if start in done:
                continue
            done.add(start)
            queue, members, ignored = [start], ([], []), 0.0
            while queue:
                if cancelled():
                    return []
                side, i = queue.pop()
                members[side].append(self.units[side][i])
                linked, left = self.links(side, i, limits, fallback)
                ignored = max(ignored, left)
                for j in linked:
                    if (1 - side, j) not in done:
                        done.add((1 - side, j))
                        queue.append((1 - side, j))
            b, a = (sorted(m, key=lambda u: u.code) for m in members)
            zones.append(Zone(b, a, QgsGeometry.unaryUnion([u.geom for u in a]), ignored))
        return zones


def comparable_zones(before, after, seeds, limits=NORMAL, cancelled=lambda: False):
    return Linker(before, after).zones(seeds, limits, cancelled)
