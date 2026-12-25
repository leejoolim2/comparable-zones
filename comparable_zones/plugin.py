# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Joolim Lee
"""Plugin entry point: a Processing provider and one button that opens its tool."""
import os

from qgis.core import QgsApplication, QgsProcessingProvider
from qgis.PyQt.QtGui import QAction, QIcon

from .algorithm import ComparableZonesAlgorithm

MENU = "Comparable Zones"


def icon():
    return QIcon(os.path.join(os.path.dirname(__file__), "icon.svg"))


class Provider(QgsProcessingProvider):
    def id(self):
        return "comparablezones"

    def name(self):
        return MENU

    def icon(self):
        return icon()

    def loadAlgorithms(self):
        self.addAlgorithm(ComparableZonesAlgorithm())


class ComparableZonesPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.action = None
        self.dialog = None

    def initProcessing(self):
        self.provider = Provider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):
        self.initProcessing()
        self.action = QAction(icon(), MENU, self.iface.mainWindow())
        self.action.triggered.connect(self.open)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToVectorMenu(MENU, self.action)

    def open(self, *_):
        import processing
        # shown, not executed: the map stays usable while the window is open
        self.dialog = processing.createAlgorithmDialog("comparablezones:comparablezones", {})
        self.dialog.show()

    def unload(self):
        if self.dialog is not None:
            try:
                self.dialog.close()
            except RuntimeError:  # already deleted by Qt
                pass
            self.dialog = None
        if self.action is not None:
            self.iface.removePluginVectorMenu(MENU, self.action)
            self.iface.removeToolBarIcon(self.action)
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None
