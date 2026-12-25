# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee


def classFactory(iface):
    from .plugin import ComparableZonesPlugin
    return ComparableZonesPlugin(iface)
