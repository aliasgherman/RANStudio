# -*- coding: utf-8 -*-
"""RANStudio: sector polygons and coverage rasters for QGIS.

This program is free software; you can redistribute it and/or modify it
under the terms of the GNU General Public License as published by the
Free Software Foundation; either version 2 of the License, or (at your
option) any later version.
"""

import csv
import math
import os
import tempfile
import time
import traceback
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, quote_plus

import numpy as np
from osgeo import gdal, osr

from qgis.PyQt.QtCore import QCoreApplication, QSettings, Qt, QTranslator
from qgis.PyQt.QtGui import QColor, QIcon
from qgis.PyQt.QtWidgets import QMessageBox, QProgressDialog

try:
    from qgis.PyQt.QtWidgets import QAction
except ImportError:  # QGIS 4 / PyQt6 keeps QAction in QtGui
    from qgis.PyQt.QtGui import QAction

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsFeatureRequest,
    QgsFillSymbol,
    QgsGeometry,
    QgsMarkerSymbol,
    QgsMessageLog,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRasterMinMaxOrigin,
    QgsRasterShader,
    QgsSingleBandPseudoColorRenderer,
    QgsSingleSymbolRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
    QgsWkbTypes,
    QgsColorRampShader,
)

from .constants import DISTOFFSET
from .field_matching import (
    COVERAGE_FIELD_SPECS,
    SITE_FIELD_SPECS,
    band_size_table,
    canonical_band,
    detect_fields,
    model_label,
    normalize_model,
)
from .site_c_aam_dialog import TelecomSiteCreatorDialog

LOG_NAME = "RANStudio"

MIN_RSRP_VALUE = -140
MAX_RSRP_VALUE = -35
MIN_WIFI_RSSI = -100
MAX_WIFI_RSSI = -30

SECTOR_PALETTE = (
    ("31,119,180,55", "31,119,180,220"),
    ("255,127,14,55", "255,127,14,220"),
    ("44,160,44,55", "44,160,44,220"),
    ("214,39,40,55", "214,39,40,220"),
    ("148,103,189,55", "148,103,189,220"),
    ("140,86,75,55", "140,86,75,220"),
    ("227,119,194,55", "227,119,194,220"),
    ("127,127,127,55", "127,127,127,220"),
)

COVERAGE_WIDGETS = (
    ("hba", "tab3_cb_field_hba", "antenna height"),
    ("beamwidth", "tab3_cb_field_beamwidth", "beamwidth"),
    ("txpower", "tab3_cb_field_txpower", "transmit power"),
    ("azimuth", "tab3_cb_field_azimuth", "azimuth"),
    ("gain", "tab3_cb_field_ant_gain", "antenna gain"),
    ("frequency", "tab3_cb_field_frequency_mhz", "frequency"),
    ("band", "tab3_cb_field_band", "band"),
    ("nrb", "tab3_cb_field_nrb", "PRB count"),
    ("model", "tab3_cb_field_modelname", "propagation model"),
)


class TelecomSiteCreator:
    """QGIS Plugin Implementation."""

    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        locale = QSettings().value("locale/userLocale") or "en"
        locale = str(locale)[0:2]
        locale_path = os.path.join(
            self.plugin_dir, "i18n", "TelecomSiteCreator_{}.qm".format(locale)
        )
        if os.path.exists(locale_path):
            self.translator = QTranslator()
            self.translator.load(locale_path)
            QCoreApplication.installTranslator(self.translator)
        self.actions = []
        self.menu = self.tr("&RANStudio")
        self.first_start = None
        self.dlg = None

    def tr(self, message):
        return QCoreApplication.translate("TelecomSiteCreator", message)

    def add_action(
        self,
        icon_path,
        text,
        callback,
        enabled_flag=True,
        add_to_menu=True,
        add_to_toolbar=True,
        status_tip=None,
        whats_this=None,
        parent=None,
    ):
        icon = QIcon(icon_path)
        action = QAction(icon, text, parent)
        action.triggered.connect(callback)
        action.setEnabled(enabled_flag)
        if status_tip is not None:
            action.setStatusTip(status_tip)
        if whats_this is not None:
            action.setWhatsThis(whats_this)
        if add_to_toolbar:
            self.iface.addToolBarIcon(action)
        if add_to_menu:
            self.iface.addPluginToMenu(self.menu, action)
        self.actions.append(action)
        return action

    def initGui(self):
        icon_path = os.path.join(self.plugin_dir, "icon.png")
        self.add_action(
            icon_path,
            text=self.tr("RANStudio"),
            callback=self.run,
            status_tip=self.tr("Create cellular sectors and simulate coverage"),
            parent=self.iface.mainWindow(),
        )
        self.first_start = True

    def unload(self):
        if self.dlg is not None:
            self.dlg.close()
            self.dlg.deleteLater()
            self.dlg = None
        for action in self.actions:
            self.iface.removePluginMenu(self.tr("&RANStudio"), action)
            self.iface.removeToolBarIcon(action)

    def run(self):
        try:
            if self.first_start:
                self.first_start = False
                self.dlg = TelecomSiteCreatorDialog(self.iface.mainWindow())
                self._wire_dialog()
                self._prefill_layers()
            self.dlg.show()
            self.dlg.raise_()
            self.dlg.activateWindow()
        except Exception as exc:
            self._log_exception()
            self.notify(
                "The plugin window could not be opened. {0}".format(exc),
                level=Qgis.MessageLevel.Critical,
            )

    def _wire_dialog(self):
        self.dlg.pb_test_connection.clicked.connect(self.action_test_db_connection)
        self.dlg.getDBTable.clicked.connect(self.action_getDBTable)
        self.dlg.pb_create_sites.clicked.connect(self.create_sites)
        self.dlg.pb_use_active_site.clicked.connect(self.use_active_for_sites)
        self.dlg.cb_input_layer.layerChanged.connect(self.input_layer_changed)
        self.dlg.pb_use_active_coverage.clicked.connect(self.use_active_for_coverage)
        self.dlg.tab3_cb_site_layername.layerChanged.connect(
            self._tab3_on_layer_changed
        )
        self.dlg.tab3_pb_compute_coverage.clicked.connect(self._tab3_run_coverage)
        ready, message = self._database_dependencies()
        if not ready:
            self.dlg.set_database_enabled(False, message)

    def _prefill_layers(self):
        active = self.iface.activeLayer()
        if isinstance(active, QgsVectorLayer):
            self._assign_layer(
                self.dlg.cb_input_layer, active, self.input_layer_changed
            )
            self._assign_layer(
                self.dlg.tab3_cb_site_layername, active, self._tab3_on_layer_changed
            )
            return
        current = self.dlg.cb_input_layer.currentLayer()
        if isinstance(current, QgsVectorLayer):
            self.input_layer_changed(current)
        current = self.dlg.tab3_cb_site_layername.currentLayer()
        if isinstance(current, QgsVectorLayer):
            self._tab3_on_layer_changed(current)

    def _assign_layer(self, combo, layer, handler):
        combo.blockSignals(True)
        combo.setLayer(layer)
        combo.blockSignals(False)
        handler(layer)

    def use_active_for_sites(self):
        layer = self.iface.activeLayer()
        if not isinstance(layer, QgsVectorLayer):
            self.alert("Select a vector layer in the Layers panel first.")
            return
        self._assign_layer(self.dlg.cb_input_layer, layer, self.input_layer_changed)

    def use_active_for_coverage(self):
        layer = self.iface.activeLayer()
        if not isinstance(layer, QgsVectorLayer):
            self.alert("Select a vector layer in the Layers panel first.")
            return
        self._assign_layer(
            self.dlg.tab3_cb_site_layername, layer, self._tab3_on_layer_changed
        )

    def notify(self, message, level=Qgis.MessageLevel.Info, title=LOG_NAME):
        durations = {
            Qgis.MessageLevel.Info: 8,
            Qgis.MessageLevel.Success: 10,
            Qgis.MessageLevel.Warning: 14,
            Qgis.MessageLevel.Critical: 0,
        }
        duration = durations.get(level, 8)
        self.iface.messageBar().pushMessage(
            title, message, level=level, duration=duration
        )
        if self.dlg is not None:
            self.dlg.message_bar.clearWidgets()
            self.dlg.message_bar.pushMessage(
                title, message, level=level, duration=duration
            )

    def alert(self, message, level=Qgis.MessageLevel.Warning, title=LOG_NAME):
        self.notify(message, level=level, title=title)
        box_icon = (
            QMessageBox.Icon.Critical
            if level == Qgis.MessageLevel.Critical
            else QMessageBox.Icon.Warning
        )
        QMessageBox(
            box_icon, title, message, QMessageBox.StandardButton.Ok, self.dlg
        ).exec()

    def _log_exception(self):
        QgsMessageLog.logMessage(
            traceback.format_exc(), LOG_NAME, Qgis.MessageLevel.Critical
        )

    def debug_msg(self, messagetext, title=LOG_NAME, level=Qgis.MessageLevel.Info):
        self.notify(messagetext, level=level, title=title or LOG_NAME)

    # ------------------------------------------------------------------
    # Site creation
    # ------------------------------------------------------------------

    def input_layer_changed(self, layer=None):
        if not isinstance(layer, QgsVectorLayer):
            layer = self.dlg.cb_input_layer.currentLayer()
        if not isinstance(layer, QgsVectorLayer):
            self.dlg.set_site_status(
                "Select a vector layer that contains one row per cell."
            )
            return
        names = [field.name() for field in layer.fields()]
        found = detect_fields(names, SITE_FIELD_SPECS)
        widgets = {
            "latitude": self.dlg.cb_latitude,
            "longitude": self.dlg.cb_longitude,
            "azimuth": self.dlg.cb_azimuth,
            "beamwidth": self.dlg.cb_beamwidth,
            "technology": self.dlg.cb_technology,
            "antennasize": self.dlg.cb_antennasize_param,
            "siteid": self.dlg.cb_siteid,
            "bands": self.dlg.cb_bands,
        }
        self._apply_detected_fields(layer, widgets, found)
        self.dlg.op_beamwidth.setChecked(bool(found["beamwidth"]))
        self.dlg.op_technology.setChecked(bool(found["technology"]))
        self.dlg.op_antennasize.setChecked(bool(found["antennasize"]))
        self.dlg.op_bands.setChecked(bool(found["bands"]))
        self.dlg.set_site_status(self._site_status_text(layer, found))

    def _site_status_text(self, layer, found):
        labels = {
            "latitude": "latitude",
            "longitude": "longitude",
            "azimuth": "azimuth",
            "beamwidth": "beamwidth",
            "technology": "technology",
            "antennasize": "sector length",
            "siteid": "site id",
            "bands": "band",
        }
        filled = [labels[role] for role, name in found.items() if name]
        missing = [
            labels[role]
            for role in ("latitude", "longitude", "azimuth")
            if not found[role]
        ]
        count = layer.featureCount()
        count_text = "{0} features".format(count) if count >= 0 else "features"
        parts = ['Layer "{0}" ({1}).'.format(layer.name(), count_text)]
        if filled:
            parts.append("Filled in {0}.".format(_join(filled)))
        if missing:
            parts.append("Still needed: {0}.".format(_join(missing)))
        else:
            parts.append("Latitude, longitude, and azimuth are set.")
        if not found["siteid"]:
            parts.append(
                "No site-id column was found, so site labels will be skipped unless you choose one."
            )
        if not found["beamwidth"]:
            parts.append("Beamwidth will use the fixed value.")
        if found["technology"]:
            parts.append("A separate layer will also be created for each technology.")
        else:
            parts.append("Sectors will be written to one layer.")
        if found.get("bands"):
            parts.append(
                "Each band gets one length and one beamwidth for the whole layer. L08 is longer and narrower than L18, then L21, then L26. L21_F1 is longer and narrower than L21_F2."
            )
        return " ".join(parts)

    def validate_inputs(self):
        layer = self.dlg.cb_input_layer.currentLayer()
        if not isinstance(layer, QgsVectorLayer):
            self.alert("Select a vector layer that contains site coordinates.")
            return False
        if layer.featureCount() == 0:
            self.alert("The selected layer has no features.")
            return False
        required = (
            (self.dlg.cb_latitude, "latitude"),
            (self.dlg.cb_longitude, "longitude"),
            (self.dlg.cb_azimuth, "azimuth"),
        )
        for widget, label in required:
            if not widget.currentField():
                self.alert(
                    "Choose the {0} field. It was not detected from the column names.".format(
                        label
                    )
                )
                return False
            if not self._field_is_usable_number(layer, widget.currentField()):
                self.alert(
                    'The {0} field "{1}" has no numeric values in the sampled rows. '
                    "Pick another column, or fix the values in the table.".format(
                        label, widget.currentField()
                    )
                )
                return False
        if self.dlg.op_beamwidth.isChecked():
            field_name = self.dlg.cb_beamwidth.currentField()
            if not field_name:
                self.alert(
                    "Select the beamwidth field, or turn off the beamwidth column and use the fixed beamwidth."
                )
                return False
            if not self._field_is_usable_number(layer, field_name):
                self.alert(
                    'The beamwidth field "{0}" is not numeric.'.format(field_name)
                )
                return False
        if self.dlg.op_antennasize.isChecked():
            field_name = self.dlg.cb_antennasize_param.currentField()
            if not field_name:
                self.alert(
                    "Select the sector-length field, or use the fixed length instead."
                )
                return False
            if not self._field_is_usable_number(layer, field_name):
                self.alert(
                    'The sector-length field "{0}" is not numeric.'.format(field_name)
                )
                return False
        if (
            self.dlg.op_technology.isChecked()
            and not self.dlg.cb_technology.currentField()
        ):
            self.alert(
                "Select the technology field, or turn off one layer per technology."
            )
            return False
        if self.dlg.op_bands.isChecked() and not self.dlg.cb_bands.currentField():
            self.alert(
                "Select the band column, or turn off nesting bands. A column named BANDS is used when it exists."
            )
            return False
        return True

    def _field_is_usable_number(self, layer, field_name):
        index = layer.fields().indexFromName(field_name)
        if index < 0:
            return False
        if layer.fields().at(index).isNumeric():
            return True
        seen = 0
        good = 0
        for feature in layer.getFeatures():
            seen += 1
            if _num(feature[field_name]) is not None:
                good += 1
            if seen >= 25:
                break
        return good > 0

    def create_sites(self):
        if not self.validate_inputs():
            return
        button = self.dlg.pb_create_sites
        button.setEnabled(False)
        try:
            self.process_features()
        except Exception as exc:
            self._log_exception()
            self.alert(
                "Sites could not be created. {0}".format(exc),
                level=Qgis.MessageLevel.Critical,
            )
        finally:
            button.setEnabled(True)

    def process_features(self):
        layer = self.dlg.cb_input_layer.currentLayer()
        lat_field = self.dlg.cb_latitude.currentField()
        lon_field = self.dlg.cb_longitude.currentField()
        azimuth_field = self.dlg.cb_azimuth.currentField()
        siteid_field = self.dlg.cb_siteid.currentField()
        beamwidth_field = (
            self.dlg.cb_beamwidth.currentField()
            if self.dlg.op_beamwidth.isChecked()
            else None
        )
        technology_field = (
            self.dlg.cb_technology.currentField()
            if self.dlg.op_technology.isChecked()
            else None
        )
        antenna_size = (
            self.dlg.cb_antennasize_param.currentField()
            if self.dlg.op_antennasize.isChecked()
            else None
        )
        band_field = (
            self.dlg.cb_bands.currentField() if self.dlg.op_bands.isChecked() else None
        )
        distance_field = self.dlg.sb_size.value()
        fixed_beamwidth = self.dlg.sb_beamwidth.value()

        text_fields = []
        for label, field_name in (
            ("latitude", lat_field),
            ("longitude", lon_field),
            ("azimuth", azimuth_field),
        ):
            index = layer.fields().indexFromName(field_name)
            if index >= 0 and not layer.fields().at(index).isNumeric():
                text_fields.append(label)
        if text_fields:
            self.notify(
                "These fields are stored as text and will be converted to numbers: {0}.".format(
                    _join(text_fields)
                ),
                level=Qgis.MessageLevel.Info,
            )

        total_tech = []
        if technology_field:
            total_tech = sorted(
                {
                    _tech_key(feature[technology_field])
                    for feature in layer.getFeatures()
                }
            )
            if len(total_tech) > 50:
                self.alert(
                    "This layer has {0} different technology values, so only the combined sector layer will be created.".format(
                        len(total_tech)
                    )
                )
                technology_field = None
                total_tech = []

        vl_d = {}
        pr_d = {}
        vl_d["__all__"], pr_d["__all__"] = self.create_layer(
            layer, "Site sectors (all)", SECTOR_PALETTE[0][0], SECTOR_PALETTE[0][1]
        )
        distances = {}
        if technology_field:
            distances = {
                name: (index * DISTOFFSET + distance_field)
                for index, name in enumerate(total_tech)
            }
            for index, tech_name in enumerate(total_tech):
                fill, outline = SECTOR_PALETTE[(index + 1) % len(SECTOR_PALETTE)]
                vl_d[tech_name], pr_d[tech_name] = self.create_layer(
                    layer, "Site sectors ({0})".format(tech_name), fill, outline
                )

        total = layer.featureCount()
        progress = QProgressDialog(
            "Creating site sectors…", "Cancel", 0, max(total, 0), self.dlg
        )
        progress.setWindowTitle(LOG_NAME)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(400)
        progress.setValue(0)

        drawn = 0
        skipped_coords = 0
        skipped_shape = 0
        cancelled = False
        band_sizes, band_labels = self._band_sizes(
            layer, band_field, lat_field, lon_field, fixed_beamwidth, distance_field
        )
        pending = []
        for order, feature in enumerate(layer.getFeatures()):
            latitude = _num(feature[lat_field])
            longitude = _num(feature[lon_field])
            if (
                latitude is None
                or longitude is None
                or not (-90 <= latitude <= 90 and -180 <= longitude <= 180)
            ):
                skipped_coords += 1
                continue
            azimuth = _num(feature[azimuth_field])
            if azimuth is None:
                azimuth = 0
            if beamwidth_field:
                beamwidth = _num(feature[beamwidth_field]) or fixed_beamwidth
            else:
                beamwidth = fixed_beamwidth
            if antenna_size and not band_field:
                length_combined = _num(feature[antenna_size]) or distance_field
            else:
                length_combined = distance_field
            length_tech = length_combined
            if technology_field and not band_field:
                length_tech = distances.get(
                    _tech_key(feature[technology_field]), distance_field
                )
            rank = 0
            if band_field:
                band_name = canonical_band(feature[band_field])
                fallback = (fixed_beamwidth, distance_field, len(band_sizes))
                if band_sizes:
                    fallback = max(band_sizes.values(), key=lambda item: item[2])
                band_beamwidth, band_length, rank = band_sizes.get(band_name, fallback)
                beamwidth = band_beamwidth
                length_combined = band_length
                length_tech = band_length
            pending.append(
                (
                    rank,
                    order,
                    feature,
                    latitude,
                    longitude,
                    azimuth,
                    beamwidth,
                    length_combined,
                    length_tech,
                )
            )

        # Wider fans are added first and sit underneath. Narrower, longer fans are added later and drawn on top.
        pending.sort(key=lambda item: (-item[6], item[7], item[1]))
        total_pending = len(pending)
        if total_pending:
            progress.setMaximum(total_pending)
        for index, item in enumerate(pending):
            if progress.wasCanceled():
                cancelled = True
                break
            if total_pending:
                progress.setValue(index)
            if index % 100 == 0:
                QCoreApplication.processEvents()
            (
                _rank,
                _order,
                feature,
                latitude,
                longitude,
                azimuth,
                beamwidth,
                length_combined,
                length_tech,
            ) = item
            attributes = list(feature.attributes())
            if technology_field:
                tech_name = _tech_key(feature[technology_field])
                if not self.add_cell_v2(
                    pr_d[tech_name],
                    attributes,
                    latitude,
                    longitude,
                    azimuth,
                    beamwidth,
                    length_tech,
                ):
                    skipped_shape += 1
                    continue
            if not self.add_cell_v2(
                pr_d["__all__"],
                attributes,
                latitude,
                longitude,
                azimuth,
                beamwidth,
                length_combined,
            ):
                skipped_shape += 1
                continue
            drawn += 1

        progress.close()
        if cancelled:
            self.notify(
                "Site creation was cancelled. Nothing was added to the map.",
                level=Qgis.MessageLevel.Info,
            )
            return
        if drawn == 0:
            self.alert(
                "No sectors were created. Check that latitude and longitude are decimal degrees."
            )
            return

        root = QgsProject.instance().layerTreeRoot()
        group = root.insertGroup(
            0, "Site sectors {0}".format(datetime.now().strftime("%Y%m%d_%H%M%S"))
        )
        for key in vl_d:
            vl_d[key].updateExtents()
            QgsProject.instance().addMapLayer(vl_d[key], False)
            group.addLayer(vl_d[key])
        site_layer = self.create_point_layer_siteids(
            layer, siteid_field, lat_field, lon_field
        )
        if site_layer is not None:
            QgsProject.instance().addMapLayer(site_layer, False)
            group.addLayer(site_layer)

        notes = ['Created {0} sectors in group "{1}".'.format(drawn, group.name())]
        if site_layer is None:
            notes.append(
                "Site labels were not added because no site-id field is selected."
            )
        if skipped_coords:
            notes.append(
                "{0} rows were skipped because latitude or longitude was missing or outside the valid range.".format(
                    skipped_coords
                )
            )
        if skipped_shape:
            notes.append(
                "{0} rows were skipped because the beamwidth was too narrow to draw.".format(
                    skipped_shape
                )
            )
        if band_field:
            notes.append(self._band_size_note(band_sizes, band_labels))
        level = (
            Qgis.MessageLevel.Warning
            if skipped_coords or skipped_shape or site_layer is None
            else Qgis.MessageLevel.Success
        )
        message = " ".join(notes)
        self.dlg.set_site_status(message)
        self.notify(message, level=level)

    def create_point_layer_siteids(
        self, current_layer, siteid_field, latitude_field, longitude_field
    ):
        if not siteid_field:
            return None
        site_vector_layer = QgsVectorLayer(
            "Point?crs=EPSG:4326", "Site labels", "memory"
        )
        provider = site_vector_layer.dataProvider()
        provider.addAttributes(list(current_layer.fields()))
        site_vector_layer.updateFields()

        seen_sites = set()
        for feature in current_layer.getFeatures():
            site_value = feature[siteid_field]
            if site_value in (None, "") or site_value in seen_sites:
                continue
            latitude = _num(feature[latitude_field])
            longitude = _num(feature[longitude_field])
            if latitude is None or longitude is None:
                continue
            seen_sites.add(site_value)
            site_feature = QgsFeature()
            site_feature.setGeometry(
                QgsGeometry.fromPointXY(QgsPointXY(longitude, latitude))
            )
            site_feature.setAttributes(list(feature.attributes()))
            provider.addFeature(site_feature)
        if not seen_sites:
            return None
        site_vector_layer.updateExtents()

        symbol = QgsMarkerSymbol.createSimple(
            {
                "name": "circle",
                "size": "2.2",
                "color": "255,255,255,0",
                "outline_color": "20,20,20,200",
                "outline_width": "0.4",
            }
        )
        site_vector_layer.setRenderer(QgsSingleSymbolRenderer(symbol))

        label_settings = QgsPalLayerSettings()
        label_settings.fieldName = siteid_field
        text_format = QgsTextFormat()
        text_format.setSize(9)
        text_format.setColor(QColor(20, 20, 20))
        buffer_settings = QgsTextBufferSettings()
        buffer_settings.setEnabled(True)
        buffer_settings.setSize(1.1)
        buffer_settings.setColor(QColor(255, 255, 255))
        text_format.setBuffer(buffer_settings)
        label_settings.setFormat(text_format)
        label_settings.placement = QgsPalLayerSettings.Placement.AroundPoint
        site_vector_layer.setLabelsEnabled(True)
        site_vector_layer.setLabeling(QgsVectorLayerSimpleLabeling(label_settings))
        site_vector_layer.triggerRepaint()
        return site_vector_layer

    def _band_sizes(
        self, layer, band_field, lat_field, lon_field, base_beamwidth, base_length
    ):
        """One beamwidth and one length for each band, taken from the whole layer."""
        if not band_field:
            return {}, {}
        values = []
        labels = {}
        for feature in layer.getFeatures():
            if _num(feature[lat_field]) is None or _num(feature[lon_field]) is None:
                continue
            raw = feature[band_field]
            values.append(raw)
            key = canonical_band(raw)
            if key and key not in labels and raw not in (None, ""):
                labels[key] = str(raw).strip()
        sizes = band_size_table(values, base_beamwidth, base_length)
        ordered = sorted(sizes, key=lambda name: sizes[name][1], reverse=True)
        table = {
            name: (beamwidth, length, index)
            for index, name in enumerate(ordered)
            for beamwidth, length in (sizes[name],)
        }
        return table, labels

    def _band_size_note(self, band_sizes, labels):
        rows = sorted(band_sizes.items(), key=lambda item: item[1][2])
        if len(rows) <= 12:
            shown = rows
            hidden = 0
        else:
            shown = rows[:8] + rows[-1:]
            hidden = len(rows) - 9
        parts = []
        for name, (beamwidth, length, _index) in shown:
            label = labels.get(name, name)
            parts.append("{0}: {1:.0f} m at {2:.0f}°".format(label, length, beamwidth))
        extra = ""
        if hidden:
            extra = " ({0} more bands between these)".format(hidden)
        return (
            "Each band has one length and one beamwidth on every site. "
            "Longest first: {0}{1}."
        ).format(", ".join(parts), extra)

    def add_cell_v2(self, provider, attrs, lat, lon, azimuth, beam_width, distance):
        beam_width = _num(beam_width)
        azimuth = _num(azimuth)
        distance = _num(distance)
        if beam_width is None or beam_width <= 0:
            beam_width = 65
        if azimuth is None:
            azimuth = 0
        if distance is None or distance <= 0:
            distance = 100
        beam_width = beam_width % 361
        azimuth = azimuth % 360
        if beam_width <= 0:
            beam_width = 360

        lat_lons = {}
        start = int(-beam_width / 2 + azimuth)
        stop = int(beam_width / 2 + azimuth)
        for bearing in range(start, stop, 1):
            point_lat, point_lon = self.get_endpoint(lon, lat, distance, bearing)
            lat_lons[bearing] = (point_lat, point_lon)
        if len(lat_lons) < 2:
            return False
        polygon = [QgsPointXY(lon, lat)]
        for bearing in lat_lons:
            polygon.append(QgsPointXY(lat_lons[bearing][1], lat_lons[bearing][0]))
        feature = QgsFeature()
        feature.setGeometry(QgsGeometry.fromPolygonXY([polygon]))
        feature.setAttributes(attrs)
        provider.addFeature(feature)
        return True

    def create_layer(self, src_layer, tgt_layer_name, fill_color, outline_color):
        layer = QgsVectorLayer("Polygon?crs=EPSG:4326", tgt_layer_name, "memory")
        provider = layer.dataProvider()
        provider.addAttributes(list(src_layer.fields()))
        layer.updateFields()
        symbol = QgsFillSymbol.createSimple(
            {
                "color": fill_color,
                "outline_color": outline_color,
                "outline_width": "0.35",
            }
        )
        renderer = QgsSingleSymbolRenderer(symbol)
        renderer.setOrderBy(
            QgsFeatureRequest.OrderBy([QgsFeatureRequest.OrderByClause("$id", True)])
        )
        renderer.setOrderByEnabled(True)
        layer.setRenderer(renderer)
        return layer, provider

    def get_endpoint(self, x1, y1, d, bearing):
        """Return latitude, longitude reached by moving ``d`` metres on ``bearing`` degrees."""
        radius_km = 6378.1
        bearing = math.radians(bearing)
        d = d / 1000.0
        lat1 = math.radians(y1)
        lon1 = math.radians(x1)
        lat2 = math.asin(
            math.sin(lat1) * math.cos(d / radius_km)
            + math.cos(lat1) * math.sin(d / radius_km) * math.cos(bearing)
        )
        lon2 = lon1 + math.atan2(
            math.sin(bearing) * math.sin(d / radius_km) * math.cos(lat1),
            math.cos(d / radius_km) - math.sin(lat1) * math.sin(lat2),
        )
        return math.degrees(lat2), math.degrees(lon2)

    # ------------------------------------------------------------------
    # Coverage
    # ------------------------------------------------------------------

    def _tab3_on_layer_changed(self, layer=None):
        if not isinstance(layer, QgsVectorLayer):
            layer = self.dlg.tab3_cb_site_layername.currentLayer()
        if not isinstance(layer, QgsVectorLayer):
            self.dlg.set_coverage_status(
                "Select a point layer, or a sector layer created by this plugin."
            )
            return
        names = [field.name() for field in layer.fields()]
        found = detect_fields(names, COVERAGE_FIELD_SPECS)
        widgets = {
            role: getattr(self.dlg, widget_name)
            for role, widget_name, _label in COVERAGE_WIDGETS
        }
        self._apply_detected_fields(layer, widgets, found)
        self.dlg.set_coverage_status(self._coverage_status_text(layer, found))

    def _coverage_status_text(self, layer, found):
        labels = {role: label for role, _widget, label in COVERAGE_WIDGETS}
        filled = [
            labels[role] for role, _widget, label in COVERAGE_WIDGETS if found.get(role)
        ]
        missing_required = [
            labels[role]
            for role in ("azimuth", "txpower", "frequency")
            if not found.get(role)
        ]
        parts = ['Layer "{0}".'.format(layer.name())]
        if filled:
            parts.append("Filled in {0}.".format(_join(filled)))
        if missing_required:
            parts.append(
                "Still needed before a simulation: {0}.".format(_join(missing_required))
            )
        if found.get("model"):
            code, count, sampled = self._dominant_model(layer, found["model"])
            if code:
                self.dlg.set_default_model(code)
                parts.append(
                    'Default model set to {0} because it is the most common recognized value in "{1}" ({2} of {3} sampled cells). '
                    "A cell with another recognized model still uses that model.".format(
                        model_label(code), found["model"], count, sampled
                    )
                )
            else:
                parts.append(
                    'Column "{0}" does not contain recognized model names. The default stays {1} until you change it.'.format(
                        found["model"], model_label(self.dlg.selected_default_model())
                    )
                )
        else:
            parts.append(
                "No model column was found. Every cell uses {0} unless you choose another default.".format(
                    model_label(self.dlg.selected_default_model())
                )
            )
        authid = layer.crs().authid() if layer.crs().isValid() else ""
        if not authid:
            parts.append(
                "This layer has no CRS. Geometry will be treated as longitude and latitude."
            )
        elif authid not in ("EPSG:4326", "CRS:84"):
            parts.append(
                "Geometry will be transformed from {0} to EPSG:4326.".format(authid)
            )
        return " ".join(parts)

    def _dominant_model(self, layer, field_name, limit=2000):
        counts = Counter()
        sampled = 0
        for feature in layer.getFeatures():
            sampled += 1
            if sampled > limit:
                break
            code = normalize_model(feature[field_name])
            if code:
                counts[code] += 1
        if not counts:
            return None, 0, min(sampled, limit)
        code, count = counts.most_common(1)[0]
        return code, count, min(sampled, limit)

    def _apply_detected_fields(self, layer, widgets, found):
        for role, widget in widgets.items():
            widget.setLayer(layer)
            match = found.get(role)
            if match:
                widget.setField(match)
            else:
                widget.setCurrentIndex(0)

    def _tab3_run_coverage(self):
        button = self.dlg.tab3_pb_compute_coverage
        button.setEnabled(False)
        try:
            self._run_coverage_work()
        except Exception as exc:
            self._log_exception()
            self.alert(
                "Coverage simulation failed. {0}".format(exc),
                level=Qgis.MessageLevel.Critical,
            )
        finally:
            button.setEnabled(True)

    def _run_coverage_work(self):
        layer = self.dlg.tab3_cb_site_layername.currentLayer()
        if not isinstance(layer, QgsVectorLayer):
            self.alert("Select a vector layer to simulate.")
            return
        if layer.featureCount() == 0:
            self.alert("The selected layer has no features.")
            return

        fields = layer.fields()
        required_widgets = (
            (self.dlg.tab3_cb_field_azimuth, "azimuth"),
            (self.dlg.tab3_cb_field_txpower, "transmit power"),
            (self.dlg.tab3_cb_field_frequency_mhz, "frequency (MHz)"),
        )
        for widget, label in required_widgets:
            if not widget.currentField():
                self.alert(
                    "Choose the {0} field before simulating. It was not detected automatically.".format(
                        label
                    )
                )
                return

        idx_h = _field_index(fields, self.dlg.tab3_cb_field_hba.currentField())
        idx_bw = _field_index(fields, self.dlg.tab3_cb_field_beamwidth.currentField())
        idx_p = _field_index(fields, self.dlg.tab3_cb_field_txpower.currentField())
        idx_g = _field_index(fields, self.dlg.tab3_cb_field_ant_gain.currentField())
        idx_band = _field_index(fields, self.dlg.tab3_cb_field_band.currentField())
        idx_azimuth = _field_index(
            fields, self.dlg.tab3_cb_field_azimuth.currentField()
        )
        idx_f = _field_index(
            fields, self.dlg.tab3_cb_field_frequency_mhz.currentField()
        )
        idx_nrb = _field_index(fields, self.dlg.tab3_cb_field_nrb.currentField())
        idx_modelname = _field_index(
            fields, self.dlg.tab3_cb_field_modelname.currentField()
        )

        geom_ok = 0
        freq_samples = []
        seen = 0
        for feature in layer.getFeatures():
            seen += 1
            geometry = feature.geometry()
            if geometry is not None and not geometry.isEmpty():
                geom_ok += 1
            frequency = _num(feature[idx_f]) if idx_f >= 0 else None
            if frequency is not None and frequency > 0:
                freq_samples.append(frequency)
            if seen >= 500 and geom_ok:
                break
        if geom_ok == 0:
            self.alert(
                "This layer has no geometries in the sampled features. "
                "Use a point layer, or create sectors first and simulate that layer. Sector polygons use the centroid."
            )
            return
        if not freq_samples:
            self.alert(
                "The frequency field has no positive numbers in the sampled rows. Enter frequency in megahertz, for example 1800."
            )
            return
        median_frequency = sorted(freq_samples)[len(freq_samples) // 2]
        if median_frequency < 20:
            answer = QMessageBox.question(
                self.dlg,
                LOG_NAME,
                "The frequency values look like gigahertz (the middle sampled value is {0}). "
                "This tool expects megahertz, for example 1800.\n\nContinue anyway?".format(
                    median_frequency
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        assumptions = []
        if idx_h < 0:
            assumptions.append("an antenna height of 30 m")
        if idx_bw < 0:
            assumptions.append("a beamwidth of 65 degrees")
        if idx_g < 0:
            assumptions.append("an antenna gain of 17 dBi")
        if idx_nrb < 0:
            assumptions.append(
                "{0} PRBs".format(self.dlg.tab3_spin_default_nrb.value())
            )
        if idx_band < 0:
            assumptions.append('one band named "all"')
        if idx_modelname < 0:
            assumptions.append(
                "the default model ({0}) for every cell".format(
                    model_label(self.dlg.selected_default_model())
                )
            )
        if assumptions:
            answer = QMessageBox.question(
                self.dlg,
                LOG_NAME,
                "Some columns are not mapped, so the simulation will use {0}.\n\nContinue?".format(
                    _join(assumptions)
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        resolution_m = self.dlg.tab3_spin_resolution.value()
        extent = self.iface.mapCanvas().extent()
        canvas_crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        if canvas_crs.isValid() and canvas_crs != wgs84:
            canvas_transform = QgsCoordinateTransform(
                canvas_crs, wgs84, QgsProject.instance()
            )
            extent = canvas_transform.transformBoundingBox(extent)
        if extent.isEmpty() or extent.width() <= 0 or extent.height() <= 0:
            self.alert("The map view is empty. Zoom to the area you want to simulate.")
            return
        resolution_deg = resolution_m / 111000.0
        cols = int(math.ceil(extent.width() / resolution_deg))
        rows = int(math.ceil(extent.height() / resolution_deg))
        if cols < 2 or rows < 2:
            self.alert(
                "The map view is smaller than two pixels. Zoom out a little, or choose a smaller pixel size."
            )
            return
        pixels = cols * rows
        if pixels > 8000000:
            self.alert(
                "This map view would be a {0} by {1} raster ({2:,} pixels) at {3} m. "
                "Zoom in, or choose a larger pixel size, and try again.".format(
                    cols, rows, pixels, resolution_m
                )
            )
            return
        if pixels > 1200000:
            answer = QMessageBox.question(
                self.dlg,
                "Large map view",
                "This will build a {0} by {1} raster ({2:,} pixels) at {3} m. "
                "It can take a while and use a lot of memory.\n\nContinue?".format(
                    cols, rows, pixels, resolution_m
                ),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.notify(
                    "Coverage simulation was not started.", level=Qgis.MessageLevel.Info
                )
                return

        layer_crs = layer.crs()
        to_wgs = None
        if layer_crs.isValid() and layer_crs != wgs84:
            to_wgs = QgsCoordinateTransform(layer_crs, wgs84, QgsProject.instance())

        fallback_model = self.dlg.selected_default_model()
        default_nrb = self.dlg.tab3_spin_default_nrb.value()
        nbiot_repetitions = self.dlg.tab3_spin_nbiot_repetition.value()
        max_simulation_distance_km = self.dlg.tab3_spin_simul_distance.value()

        band_groups = {}
        for feature in layer.getFeatures():
            if idx_band < 0:
                band_val = "all"
            else:
                raw_band = feature[idx_band]
                band_val = "all" if raw_band in (None, "") else str(raw_band)
            band_groups.setdefault(band_val, []).append(feature)

        total_features = sum(len(items) for items in band_groups.values())
        progress = QProgressDialog(
            "Simulating coverage…", "Cancel", 0, max(total_features, 1), self.dlg
        )
        progress.setWindowTitle(LOG_NAME)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)

        output_prefix = "Coverage_{0}".format(datetime.now().strftime("%Y%m%d_%H%M%S"))
        group = None
        processed = 0
        computed = 0
        cancelled = False
        unknown_model = 0
        bad_geometry = 0
        bad_azimuth = 0
        bad_power = 0
        bad_frequency = 0
        fallback_counts = Counter()
        used_nbiot = False
        bands_saved = 0

        for band_name, features in band_groups.items():
            if cancelled:
                break
            raster_np_array = np.full((rows, cols), MIN_RSRP_VALUE, dtype=np.float32)
            wifi_rssi_np = np.full((rows, cols), MIN_WIFI_RSSI, dtype=np.float32)
            band_computed = 0

            for feature in features:
                if progress.wasCanceled():
                    cancelled = True
                    break
                processed += 1
                progress.setValue(min(processed, total_features))
                progress.setLabelText(
                    "Simulating {0} ({1} of {2})".format(
                        band_name, processed, total_features
                    )
                )
                QCoreApplication.processEvents()

                geometry = feature.geometry()
                if geometry is None or geometry.isEmpty():
                    bad_geometry += 1
                    continue
                point = self._get_point_from_geometry(geometry)
                if point is None:
                    bad_geometry += 1
                    continue
                if to_wgs is not None:
                    try:
                        point = to_wgs.transform(point)
                    except Exception:
                        bad_geometry += 1
                        continue

                azimuth = _num(feature[idx_azimuth]) if idx_azimuth >= 0 else None
                power = _num(feature[idx_p]) if idx_p >= 0 else None
                frequency = _num(feature[idx_f]) if idx_f >= 0 else None
                if azimuth is None:
                    bad_azimuth += 1
                    continue
                if power is None:
                    bad_power += 1
                    continue
                if frequency is None or frequency <= 0:
                    bad_frequency += 1
                    continue

                height = _mapped_or_default(
                    feature, idx_h, 30.0, fallback_counts, "height"
                )
                beamwidth = _mapped_or_default(
                    feature, idx_bw, 65.0, fallback_counts, "beamwidth"
                )
                gain = _mapped_or_default(feature, idx_g, 17.0, fallback_counts, "gain")
                nrb_value = _mapped_or_default(
                    feature, idx_nrb, float(default_nrb), fallback_counts, "nrb"
                )
                if height <= 0:
                    height = 30.0
                    fallback_counts["height"] += 1
                if beamwidth <= 0:
                    beamwidth = 65.0
                    fallback_counts["beamwidth"] += 1
                nrb_value = max(1, int(nrb_value))

                if idx_modelname < 0:
                    model = fallback_model
                else:
                    model = normalize_model(feature[idx_modelname])
                    if model is None:
                        model = fallback_model
                        if feature[idx_modelname] not in (None, ""):
                            unknown_model += 1
                if "NBIOT" in model:
                    used_nbiot = True
                repetition_count = max(1, int(nbiot_repetitions))
                rep_gain = (
                    (10 * math.log10(repetition_count)) if "NBIOT" in model else 0.0
                )

                self._compute_coverage(
                    raster_data=raster_np_array,
                    wifi_rssi_data=wifi_rssi_np,
                    extent=extent,
                    resolution_deg=resolution_deg,
                    site_x=point.x(),
                    site_y=point.y(),
                    site_height=height,
                    user_height=1.5,
                    azimuth=azimuth,
                    beamwidth=beamwidth,
                    power_dbm=power,
                    gain_dbi=gain + rep_gain,
                    frequency_mhz=frequency,
                    model=model,
                    max_dist_km=max_simulation_distance_km,
                    n_rb=(1 if "NBIOT" in model else int(nrb_value)),
                )
                band_computed += 1
                computed += 1

            if cancelled or band_computed == 0:
                continue

            if group is None:
                group = (
                    QgsProject.instance().layerTreeRoot().insertGroup(0, output_prefix)
                )
            rsrp_gap = raster_np_array <= MIN_RSRP_VALUE
            wifi_gap = wifi_rssi_np <= MIN_WIFI_RSSI
            has_rsrp = bool(np.any(np.logical_not(rsrp_gap)))
            has_wifi = bool(np.any(np.logical_not(wifi_gap)))
            if not has_rsrp and not has_wifi:
                continue
            safe_band = (
                "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in band_name)[
                    :40
                ]
                or "all"
            )
            if has_wifi:
                wifi_out = np.where(wifi_gap, -9999, wifi_rssi_np)
                self._save_raster_layer(
                    wifi_out,
                    extent,
                    cols,
                    rows,
                    resolution_deg,
                    "{0}_WiFi_{1}".format(output_prefix, safe_band),
                    "wifi_rssi",
                    group,
                )
            if has_rsrp:
                rsrp_out = np.where(rsrp_gap, -9999, raster_np_array)
                self._save_raster_layer(
                    rsrp_out,
                    extent,
                    cols,
                    rows,
                    resolution_deg,
                    "{0}_RSRP_{1}".format(output_prefix, safe_band),
                    "rsrp",
                    group,
                )
            bands_saved += 1

        progress.close()
        if cancelled and bands_saved == 0:
            self.notify(
                "Coverage simulation was cancelled. Nothing was added to the map.",
                level=Qgis.MessageLevel.Info,
            )
            return
        if computed == 0 or bands_saved == 0:
            self.alert(
                "No cells could be simulated. Check azimuth, transmit power, frequency, and that the layer has point or polygon geometry."
            )
            return

        warnings = []
        details = []
        if cancelled:
            warnings.append("The run was cancelled. Completed bands were kept.")
        if unknown_model:
            warnings.append(
                "{0} cells had an unrecognized model name. {1} was used for them.".format(
                    unknown_model, model_label(fallback_model)
                )
            )
        fallback_labels = {
            "height": "antenna height (30 m)",
            "beamwidth": "beamwidth (65 degrees)",
            "gain": "antenna gain (17 dBi)",
            "nrb": "PRB count ({0})".format(default_nrb),
        }
        for key, label in fallback_labels.items():
            if fallback_counts[key]:
                warnings.append(
                    "{0} cells used the default {1}.".format(
                        fallback_counts[key], label
                    )
                )
        if bad_geometry:
            warnings.append("{0} features had no usable geometry.".format(bad_geometry))
        if bad_azimuth:
            warnings.append(
                "{0} cells were skipped because azimuth was not numeric.".format(
                    bad_azimuth
                )
            )
        if bad_power:
            warnings.append(
                "{0} cells were skipped because transmit power was not numeric.".format(
                    bad_power
                )
            )
        if bad_frequency:
            warnings.append(
                "{0} cells were skipped because frequency was missing or not positive.".format(
                    bad_frequency
                )
            )
        if used_nbiot and nbiot_repetitions > 1:
            details.append(
                "NB-IoT repetition gain was applied as 10 log10({0}) dB.".format(
                    int(nbiot_repetitions)
                )
            )

        message = 'Added coverage for {0} band(s) in the group "{1}". {2}'.format(
            bands_saved, output_prefix, " ".join(warnings + details)
        ).strip()
        level = Qgis.MessageLevel.Warning if warnings else Qgis.MessageLevel.Success
        self.dlg.set_coverage_status(message)
        self.notify(message, level=level)

    def _get_point_from_geometry(self, geom):
        if geom.type() == QgsWkbTypes.GeometryType.PointGeometry:
            if geom.isMultipart():
                points = geom.asMultiPoint()
                return points[0] if points else None
            return geom.asPoint()
        centroid = geom.centroid()
        return centroid.asPoint() if centroid and not centroid.isEmpty() else None

    def _save_raster_layer(
        self, data, extent, cols, rows, res, layer_name, legend_type, group
    ):
        temp_dir = tempfile.gettempdir()
        timestamp = int(time.time() * 1000)
        output_file = os.path.join(
            temp_dir, "{0}_{1}.tif".format(layer_name, timestamp)
        )
        driver = gdal.GetDriverByName("GTiff")
        out_raster = driver.Create(output_file, cols, rows, 1, gdal.GDT_Float32)
        out_raster.SetGeoTransform(
            (extent.xMinimum(), res, 0, extent.yMaximum(), 0, -res)
        )
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4326)

        if hasattr(srs, "SetAxisMappingStrategy"):
            srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

        out_raster.SetProjection(srs.ExportToWkt())
        out_band = out_raster.GetRasterBand(1)
        out_band.WriteArray(data)
        out_band.SetNoDataValue(-9999)
        out_band.FlushCache()
        out_raster = None

        raster_layer = QgsRasterLayer(output_file, layer_name)
        if not raster_layer.isValid():
            self.notify(
                'Could not load the raster "{0}".'.format(layer_name),
                level=Qgis.MessageLevel.Warning,
            )
            return
        self.apply_color_ramp_discrete(
            raster_layer=raster_layer, legend_type=legend_type
        )
        raster_layer.setOpacity(0.75)
        QgsProject.instance().addMapLayer(raster_layer, False)
        group.addLayer(raster_layer)

    def apply_color_ramp_discrete(
        self, raster_layer, use_discrete_colors=True, legend_type="rsrp"
    ):
        provider = raster_layer.dataProvider()
        if legend_type == "rsrp":
            color_ramp_items = [
                QgsColorRampShader.ColorRampItem(
                    -120, QColor(0, 0, 0), "< -120 dBm (No signal)"
                ),
                QgsColorRampShader.ColorRampItem(
                    -110, QColor(255, 0, 0), "-120 to -110 dBm (Very poor)"
                ),
                QgsColorRampShader.ColorRampItem(
                    -100, QColor(255, 165, 0), "-110 to -100 dBm (Poor)"
                ),
                QgsColorRampShader.ColorRampItem(
                    -90, QColor(255, 255, 0), "-100 to -90 dBm (Fair)"
                ),
                QgsColorRampShader.ColorRampItem(
                    -80, QColor(0, 255, 0), "-90 to -80 dBm (Good)"
                ),
                QgsColorRampShader.ColorRampItem(
                    999, QColor(0, 0, 255), "> -80 dBm (Excellent)"
                ),
            ]
        else:
            color_ramp_items = [
                QgsColorRampShader.ColorRampItem(
                    -90, QColor(0, 0, 0), "< -90 dBm (Very weak)"
                ),
                QgsColorRampShader.ColorRampItem(
                    -80, QColor(255, 0, 0), "-90 to -80 dBm"
                ),
                QgsColorRampShader.ColorRampItem(
                    -70, QColor(255, 165, 0), "-80 to -70 dBm"
                ),
                QgsColorRampShader.ColorRampItem(
                    -60, QColor(255, 255, 0), "-70 to -60 dBm"
                ),
                QgsColorRampShader.ColorRampItem(
                    -50, QColor(0, 255, 0), "-60 to -50 dBm"
                ),
                QgsColorRampShader.ColorRampItem(
                    999, QColor(0, 0, 255), "> -50 dBm (Excellent)"
                ),
            ]

        color_ramp_shader = QgsColorRampShader()
        if use_discrete_colors:
            color_ramp_shader.setColorRampType(
                QgsColorRampShader.ColorRampType.Discrete
            )
        else:
            color_ramp_shader.setColorRampType(
                QgsColorRampShader.ColorRampType.Interpolated
            )
        color_ramp_shader.setColorRampItemList(color_ramp_items)
        shader = QgsRasterShader()
        shader.setRasterShaderFunction(color_ramp_shader)
        renderer = QgsSingleBandPseudoColorRenderer(provider, 1, shader)
        if legend_type == "rsrp":
            renderer.setClassificationMin(MIN_RSRP_VALUE)
            renderer.setClassificationMax(MAX_RSRP_VALUE)
        else:
            renderer.setClassificationMin(MIN_WIFI_RSSI)
            renderer.setClassificationMax(MAX_WIFI_RSSI)
        renderer.setMinMaxOrigin(QgsRasterMinMaxOrigin())
        raster_layer.setRenderer(renderer)
        raster_layer.triggerRepaint()

    def _compute_coverage(
        self,
        raster_data,
        wifi_rssi_data,
        extent,
        resolution_deg,
        site_x,
        site_y,
        azimuth,
        beamwidth,
        power_dbm,
        gain_dbi,
        frequency_mhz,
        model,
        max_dist_km,
        site_height,
        user_height=1.5,
        n_rb=50,
    ):
        rows, cols = raster_data.shape
        x_coords = extent.xMinimum() + (np.arange(cols) + 0.5) * resolution_deg
        y_coords = extent.yMaximum() - (np.arange(rows) + 0.5) * resolution_deg
        xx, yy = np.meshgrid(x_coords, y_coords)

        lat_rad = np.deg2rad(site_y)
        dx = (xx - site_x) * 111320 * np.cos(lat_rad)
        dy = (yy - site_y) * 110540
        d_2d = np.sqrt(dx**2 + dy**2)
        d_3d = np.sqrt(d_2d**2 + (site_height - user_height) ** 2)
        valid_mask = (d_2d >= 10) & (d_2d <= max_dist_km * 1000)
        if not np.any(valid_mask):
            return

        bearings = np.degrees(np.arctan2(dy, dx))
        bearings[bearings < 0] += 360
        angle_diff = np.abs(bearings - azimuth)
        angle_diff = np.where(angle_diff > 180, 360 - angle_diff, angle_diff)
        antenna_loss = np.minimum(12 * (angle_diff / beamwidth) ** 2, 25)

        f_ghz = frequency_mhz / 1000.0
        f_hz = frequency_mhz * 1e6
        h_bs = site_height
        h_ut = user_height
        h_bs_eff = h_bs - 1
        h_ut_eff = h_ut - 1
        d_bp = 4 * h_bs_eff * h_ut_eff * f_hz / 3e8
        path_loss = np.full_like(d_2d, np.inf)
        if model == "WIFI":
            shadow_sigma = 5
        elif "NLOS" in model:
            shadow_sigma = 6
        elif "LOS" in model:
            shadow_sigma = 4
        else:
            shadow_sigma = 6
        shadow = np.random.normal(0, shadow_sigma, size=d_2d.shape)

        if model == "3GPP_UMA_LOS" or model == "NBIOT_UMA_LOS":
            mask1 = (d_2d <= d_bp) & valid_mask
            mask2 = (d_2d > d_bp) & valid_mask
            path_loss[mask1] = 28.0 + 22 * np.log10(d_3d[mask1]) + 20 * np.log10(f_ghz)
            path_loss[mask2] = (
                28.0
                + 40 * np.log10(d_3d[mask2])
                + 20 * np.log10(f_ghz)
                - 9 * np.log10(d_bp**2 + (h_bs - h_ut) ** 2)
            )
        elif model == "3GPP_UMA_NLOS" or model == "NBIOT_UMA_NLOS":
            pl_los = 28 + 22 * np.log10(d_3d) + 20 * np.log10(f_ghz)
            pl_nlos = (
                13.54
                + 39.08 * np.log10(d_2d)
                + 20 * np.log10(f_ghz)
                - 0.6 * (h_ut - 1.5)
            )
            path_loss[valid_mask] = np.maximum(pl_los[valid_mask], pl_nlos[valid_mask])
        elif model == "3GPP_UMI_LOS":
            mask1 = (d_2d <= d_bp) & valid_mask
            mask2 = (d_2d > d_bp) & valid_mask
            path_loss[mask1] = 32.4 + 21 * np.log10(d_3d[mask1]) + 20 * np.log10(f_ghz)
            path_loss[mask2] = (
                32.4
                + 40 * np.log10(d_3d[mask2])
                + 20 * np.log10(f_ghz)
                - 9.5 * np.log10(d_bp**2 + (h_bs - h_ut) ** 2)
            )
        elif model == "3GPP_UMI_NLOS":
            pl_los = 32.4 + 21 * np.log10(d_3d) + 20 * np.log10(f_ghz)
            pl_nlos = (
                35.3 * np.log10(d_2d)
                + 22.4
                + 21.3 * np.log10(f_ghz)
                - 0.3 * (h_ut - 1.5)
            )
            path_loss[valid_mask] = np.maximum(pl_los[valid_mask], pl_nlos[valid_mask])
        elif model == "FREE_SPACE_PATH_LOSS":
            d_km = d_2d / 1000.0
            path_loss[valid_mask] = (
                20 * np.log10(d_km[valid_mask]) + 20 * np.log10(frequency_mhz) + 32.44
            )
        elif model == "OKUMURA_HATA_URBAN":
            a_hm = (1.1 * np.log10(frequency_mhz) - 0.7) * h_ut - (
                1.56 * np.log10(frequency_mhz) - 0.8
            )
            d_km = d_2d / 1000.0
            path_loss[valid_mask] = (
                69.55
                + 26.16 * np.log10(frequency_mhz)
                - 13.82 * np.log10(h_bs)
                - a_hm
                + (44.9 - 6.55 * np.log10(h_bs)) * np.log10(d_km[valid_mask])
            )
        elif model == "WIFI":
            # ITU-R P.1238 indoor model, one floor. RSSI is total received power.
            distance_exponent = 30.0 if frequency_mhz < 4000 else 31.0
            distance_m = np.maximum(d_2d, 1.0)
            path_loss[valid_mask] = (
                20 * np.log10(frequency_mhz)
                + distance_exponent * np.log10(distance_m[valid_mask])
                - 28.0
            )
        else:
            raise NotImplementedError("Unknown model: {0}".format(model))

        path_loss = path_loss + shadow
        if model == "WIFI":
            rssi = power_dbm + gain_dbi - antenna_loss - path_loss
            rssi = np.where(valid_mask, rssi, MIN_WIFI_RSSI)
            wifi_rssi_data[:] = np.maximum(wifi_rssi_data, rssi)
            return

        n_re = n_rb * 12
        tx_power_per_re = power_dbm - 10 * np.log10(n_re)
        rsrp = tx_power_per_re + gain_dbi - antenna_loss - path_loss
        rsrp = np.where(valid_mask, rsrp, MIN_RSRP_VALUE)
        raster_data[:] = np.maximum(raster_data, rsrp)

    # ------------------------------------------------------------------
    # Database
    # ------------------------------------------------------------------

    def _database_dependencies(self):
        missing = []
        try:
            import sqlalchemy  # noqa: F401
        except Exception:
            missing.append("sqlalchemy")
        try:
            import pymysql  # noqa: F401
        except Exception:
            missing.append("pymysql")
        if not missing:
            return True, ""
        names = missing[0] if len(missing) == 1 else " and ".join(missing)
        return False, (
            "Database download needs the Python package {0} installed in QGIS. "
            "Creating sites and simulating coverage do not need it. "
            "From the QGIS Python Console: import subprocess, sys; "
            "subprocess.check_call([sys.executable, '-m', 'pip', 'install', 'sqlalchemy', 'pymysql']). "
            "Then disable and enable this plugin."
        ).format(names)

    def action_test_db_connection(self):
        ready, message = self._database_dependencies()
        if not ready:
            self.alert(message)
            return
        settings = self.dlg.database_settings()
        self.dlg.save_database_settings()
        if not settings["host"] or not settings["user"]:
            self.alert("Enter the database host and user name first.")
            return
        try:
            import sqlalchemy as sqlalchemy_module
            from sqlalchemy import text

            engine = sqlalchemy_module.create_engine(
                self._db_url(settings), connect_args={"connect_timeout": 10}
            )
            try:
                with engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
            finally:
                engine.dispose()
            self.notify(
                "Database connection succeeded.", level=Qgis.MessageLevel.Success
            )
        except Exception as exc:
            self._log_exception()
            self.alert(
                "Could not connect to the database. {0}".format(
                    self._public_db_error(exc, settings)
                ),
                level=Qgis.MessageLevel.Critical,
            )

    def action_getDBTable(self):
        ready, message = self._database_dependencies()
        if not ready:
            self.alert(message)
            return
        settings = self.dlg.database_settings()
        self.dlg.save_database_settings()
        if not settings["host"] or not settings["user"]:
            self.alert("Enter the database host and user name first.")
            return
        if not settings["sql"]:
            self.alert("Enter a SQL query to download.")
            return
        if settings["use_geometry"] and (
            not settings["x_field"] or not settings["y_field"]
        ):
            self.alert(
                "Enter the longitude and latitude column names, or turn off point geometry."
            )
            return

        button = self.dlg.getDBTable
        button.setEnabled(False)
        csv_path = None
        try:
            layer_name = "{0}_{1}".format(
                settings["layer_name"], datetime.now().strftime("%Y%m%d_%H%M%S")
            )
            handle = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
            csv_path = handle.name
            handle.close()
            headers, count = self._download_query(settings, csv_path)
            if headers is None:
                self.notify("Download cancelled.", level=Qgis.MessageLevel.Info)
                self._remove_file(csv_path)
                return
            x_field = settings["x_field"]
            y_field = settings["y_field"]
            if settings["use_geometry"]:
                resolved_x = _match_header(x_field, headers)
                resolved_y = _match_header(y_field, headers)
                if resolved_x and resolved_y:
                    x_field, y_field = resolved_x, resolved_y
                else:
                    preview = ", ".join(headers[:12]) or "(no columns)"
                    self.notify(
                        'The result has no "{0}" and "{1}" columns. Columns start with: {2}. '
                        "The table was added without points on the map.".format(
                            settings["x_field"], settings["y_field"], preview
                        ),
                        level=Qgis.MessageLevel.Warning,
                    )
                    x_field, y_field = None, None
            else:
                x_field, y_field = None, None
            layer = self.load_csv_as_layer(csv_path, layer_name, x_field, y_field)
            if layer is None:
                return
            self.notify(
                'Added "{0}" with {1} rows. You can draw sectors from it on the Create sites tab.'.format(
                    layer_name, count
                ),
                level=Qgis.MessageLevel.Success,
            )
        except Exception as exc:
            self._log_exception()
            self.alert(
                "The table could not be downloaded. {0}".format(
                    self._public_db_error(exc, settings)
                ),
                level=Qgis.MessageLevel.Critical,
            )
            if csv_path:
                self._remove_file(csv_path)
        finally:
            button.setEnabled(True)

    def _download_query(self, settings, csv_path):
        import sqlalchemy as sqlalchemy_module
        from sqlalchemy import text

        progress = QProgressDialog("Downloading rows…", "Cancel", 0, 0, self.dlg)
        progress.setWindowTitle(LOG_NAME)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        engine = None
        try:
            engine = sqlalchemy_module.create_engine(
                self._db_url(settings), connect_args={"connect_timeout": 10}
            )
            with engine.connect() as connection:
                result = connection.execute(text(settings["sql"]))
                headers = list(result.keys())
                count = 0
                with open(csv_path, "w", newline="", encoding="utf-8") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(headers)
                    for row in result:
                        if progress.wasCanceled():
                            return None, 0
                        writer.writerow(list(row))
                        count += 1
                        if count % 2000 == 0:
                            progress.setLabelText("Downloaded {0} rows…".format(count))
                            QCoreApplication.processEvents()
            return headers, count
        finally:
            progress.close()
            if engine is not None:
                engine.dispose()

    def _db_url(self, settings):
        user = quote_plus(settings["user"])
        password = quote_plus(settings["password"])
        auth = "{0}:{1}".format(user, password) if settings["password"] else user
        url = "mysql+pymysql://{0}@{1}:{2}/".format(
            auth, settings["host"], int(settings["port"])
        )
        if settings["database"]:
            url += quote_plus(settings["database"])
        return url

    def _public_db_error(self, exc, settings):
        text = str(exc)
        password = settings.get("password") or ""
        if password:
            text = text.replace(password, "*****")
            text = text.replace(quote_plus(password), "*****")
        return text

    def _remove_file(self, path):
        if not path or not os.path.isfile(path):
            return
        try:
            os.remove(path)
        except OSError as exc:
            QgsMessageLog.logMessage(
                "Temporary file was left in place: {0}".format(exc),
                LOG_NAME,
                Qgis.MessageLevel.Warning,
            )

    def load_csv_as_layer(
        self, csv_path, layer_name, x_field=None, y_field=None, delimiter=","
    ):
        path = quote(Path(csv_path).as_posix(), safe="/:")
        parts = ["delimiter={0}".format(delimiter), "detectTypes=yes"]
        if x_field and y_field:
            parts.extend(
                [
                    "xField={0}".format(quote(x_field)),
                    "yField={0}".format(quote(y_field)),
                    "crs=EPSG:4326",
                    "geomType=point",
                ]
            )
        uri = "file:///{0}?{1}".format(path, "&".join(parts))
        QgsApplication.processEvents()
        layer = self.iface.addVectorLayer(uri, layer_name, "delimitedtext")
        if not layer or not layer.isValid():
            self.alert(
                "The CSV was written but QGIS could not open it as a layer.",
                level=Qgis.MessageLevel.Warning,
            )
            return None
        return layer


def _field_index(fields, name):
    if not name:
        return -1
    return fields.indexFromName(name)


def _num(value):
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value or value.lower() in {"null", "none", "nan", "na"}:
            return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _mapped_or_default(feature, index, default, counter, key):
    if index < 0:
        counter[key] += 1
        return default
    value = _num(feature[index])
    if value is None:
        counter[key] += 1
        return default
    return value


def _tech_key(value):
    if value in (None, ""):
        return "Unknown"
    return str(value)


def _join(items):
    items = [item for item in items if item]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return "{0} and {1}".format(", ".join(items[:-1]), items[-1])


def _match_header(requested, headers):
    if requested in headers:
        return requested
    lowered = {str(name).lower(): name for name in headers}
    return lowered.get(str(requested).lower())
