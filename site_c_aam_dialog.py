# -*- coding: utf-8 -*-
"""Dialog for RANStudio.

The window is built in code so the three tools stay in one resizable layout:
create sites, simulate coverage, and download a database table.

This program is free software; you can redistribute it and/or modify it
under the terms of the GNU General Public License as published by the
Free Software Foundation; either version 2 of the License, or (at your
option) any later version.
"""

import os

from qgis.PyQt.QtCore import QSettings, Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QFont, QIcon
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from qgis.core import QgsMapLayerProxyModel
from qgis.gui import QgsFieldComboBox, QgsMapLayerComboBox, QgsMessageBar

from .constants import APPVERSION, DEFAULT_INVENTORY_SQL, SETTINGS_GROUP
from .field_matching import DEFAULT_COVERAGE_MODEL, MODEL_CHOICES


def _hint(text):
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def _field_combo():
    combo = QgsFieldComboBox()
    combo.setAllowEmptyFieldName(True)
    combo.setToolTip("Leave blank when this value is not in the layer. A default is used where the tool allows it.")
    return combo


def _scroll(inner):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidget(inner)
    return scroll


class TelecomSiteCreatorDialog(QDialog):
    def __init__(self, parent=None):
        super(TelecomSiteCreatorDialog, self).__init__(parent)
        self.setWindowTitle("RANStudio")
        self.setMinimumSize(700, 560)
        self.resize(840, 700)
        icon_path = os.path.join(os.path.dirname(__file__), "icon.png")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.message_bar = QgsMessageBar()
        self.message_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.message_bar.setMinimumHeight(32)

        self.tab_widget = QTabWidget()
        self.tab_widget.setDocumentMode(True)
        self.tab_widget.addTab(self._build_sites_tab(), "Create sites")
        self.tab_widget.addTab(self._build_coverage_tab(), "Coverage simulation")
        self.tab_widget.addTab(self._build_database_tab(), "Database")

        footer = QHBoxLayout()
        footer_label = QLabel(
            'Developer: Ali Asgher Mansoor Habiby · '
            '<a href="https://www.linkedin.com/in/aamhabiby">www.linkedin.com/in/aamhabiby</a>'
        )
        footer_label.setOpenExternalLinks(True)
        footer_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.pb_help = QPushButton("Help")
        self.pb_help.clicked.connect(self._open_help)
        self.pb_close = QPushButton("Close")
        self.pb_close.clicked.connect(self.close)
        footer.addWidget(footer_label)
        footer.addStretch(1)
        footer.addWidget(self.pb_help)
        footer.addWidget(self.pb_close)

        root = QVBoxLayout()
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)
        intro = _hint(
            "Version {version}. Draw cellular sectors from a table, or simulate coverage "
            "on the area currently visible on the map. The database tab is optional.".format(version=APPVERSION)
        )
        root.addWidget(intro)
        root.addWidget(self.message_bar)
        root.addWidget(self.tab_widget, 1)
        root.addLayout(footer)
        self.setLayout(root)

        self.setStyleSheet(
            "QGroupBox { font-weight: 600; margin-top: 8px; }"
            "QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }"
            "QPushButton#pb_create_sites, QPushButton#tab3_pb_compute_coverage, QPushButton#getDBTable {"
            " padding: 8px 14px; font-weight: 600; }"
        )
        self._connect_option_toggles()
        self._sync_site_options()
        self._sync_geometry_fields()
        self._load_database_settings()

    def _build_sites_tab(self):
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 4, 4, 4)

        source = QGroupBox("Site table")
        source_form = QFormLayout(source)
        self.cb_input_layer = QgsMapLayerComboBox()
        self.cb_input_layer.setFilters(QgsMapLayerProxyModel.Filter.VectorLayer)
        self.cb_input_layer.setShowCrs(True)
        self.cb_input_layer.setToolTip("Vector layer or delimited table that contains one row per cell.")
        self.pb_use_active_site = QPushButton("Use the layer selected in the Layers panel")
        source_form.addRow("Layer", self.cb_input_layer)
        source_form.addRow(self.pb_use_active_site)
        source_form.addRow(_hint(
            "Latitude, longitude, azimuth, beamwidth, technology, sector length, and site id "
            "are filled in when the column names match. Columns stored as text are accepted when the values are numeric."
        ))
        layout.addWidget(source)

        position = QGroupBox("Where to draw each sector")
        position_form = QFormLayout(position)
        self.cb_siteid = _field_combo()
        self.cb_latitude = _field_combo()
        self.cb_longitude = _field_combo()
        self.cb_azimuth = _field_combo()
        position_form.addRow("Site id or site name", self.cb_siteid)
        position_form.addRow("Latitude", self.cb_latitude)
        position_form.addRow("Longitude", self.cb_longitude)
        position_form.addRow("Azimuth (degrees)", self.cb_azimuth)
        position_form.addRow(_hint("Latitude and longitude are decimal degrees. Azimuth is degrees clockwise from north."))
        layout.addWidget(position)

        shape = QGroupBox("Sector shape")
        shape_form = QFormLayout(shape)
        self.sb_size = QSpinBox()
        self.sb_size.setRange(20, 20000)
        self.sb_size.setValue(100)
        self.sb_size.setSuffix(" m")
        self.sb_size.setToolTip("Length of the sector polygon when a length column is not used.")
        self.op_antennasize = QCheckBox("Use a sector-length column instead of the fixed length")
        self.cb_antennasize_param = _field_combo()
        self.sb_beamwidth = QSpinBox()
        self.sb_beamwidth.setRange(1, 360)
        self.sb_beamwidth.setValue(65)
        self.sb_beamwidth.setSuffix(" °")
        self.sb_beamwidth.setToolTip("Horizontal beamwidth used for every cell when a beamwidth column is not used.")
        self.op_beamwidth = QCheckBox("Use a beamwidth column instead of the fixed beamwidth")
        self.cb_beamwidth = _field_combo()
        shape_form.addRow("Fixed sector length", self.sb_size)
        shape_form.addRow(self.op_antennasize)
        shape_form.addRow("Sector-length column (m)", self.cb_antennasize_param)
        shape_form.addRow("Fixed beamwidth", self.sb_beamwidth)
        shape_form.addRow(self.op_beamwidth)
        shape_form.addRow("Beamwidth column (degrees)", self.cb_beamwidth)
        self.op_bands = QCheckBox("Use one global size for each band")
        self.cb_bands = _field_combo()
        self.cb_bands.setToolTip("Optional. A column named BANDS is selected when it exists.")
        shape_form.addRow(self.op_bands)
        shape_form.addRow("Band column", self.cb_bands)
        shape_form.addRow(_hint(
            "Optional. Sorted by the band number, then the carrier, for the whole layer. "
            "L08 is the longest and narrowest, then L18, L21_F1, L21_F2, and L26. "
            "L18_F1 and G18_F1 are the same size. "
            "Every cell with that band text uses that size on every site. "
            "A longer sector also has a narrower arc. "
            "While this is on, the length and beamwidth columns are not used. "
            "The fixed length is the longest sector. The fixed beamwidth is the widest. "
            "Bands that reach that beamwidth stay at it. "
            "Wide sectors are drawn first. Narrower, longer sectors are drawn on top."
        ))
        layout.addWidget(shape)

        technology = QGroupBox("Output layers")
        technology_form = QFormLayout(technology)
        self.op_technology = QCheckBox("Also create one layer per technology")
        self.cb_technology = _field_combo()
        technology_form.addRow(self.op_technology)
        technology_form.addRow("Technology column", self.cb_technology)
        technology_form.addRow(_hint(
            "A combined sector layer is always created. With the option above, each technology is also written "
            "to its own layer and drawn slightly longer so the layers can be compared."
        ))
        layout.addWidget(technology)
        layout.addStretch(1)

        page = QWidget()
        page_layout = QVBoxLayout(page)
        self.site_detection = _hint("Select a layer. Matching columns are filled in automatically.")
        self.pb_create_sites = QPushButton("Create site sectors")
        self.pb_create_sites.setObjectName("pb_create_sites")
        page_layout.addWidget(_scroll(inner), 1)
        page_layout.addWidget(self.site_detection)
        page_layout.addWidget(self.pb_create_sites)
        return page

    def _build_coverage_tab(self):
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 4, 4, 4)

        source = QGroupBox("Cells to simulate")
        source_form = QFormLayout(source)
        self.tab3_cb_site_layername = QgsMapLayerComboBox()
        self.tab3_cb_site_layername.setFilters(QgsMapLayerProxyModel.Filter.VectorLayer)
        self.tab3_cb_site_layername.setShowCrs(True)
        self.tab3_cb_site_layername.setToolTip(
            "Point layer of cells, or a sector layer. Sector polygons are simulated from their centroid."
        )
        self.pb_use_active_coverage = QPushButton("Use the layer selected in the Layers panel")
        source_form.addRow("Layer", self.tab3_cb_site_layername)
        source_form.addRow(self.pb_use_active_coverage)
        source_form.addRow(_hint(
            "The raster covers the current map view, transformed to EPSG:4326. "
            "Zoom in before starting. Point geometry is used as the antenna location. "
            "A layer in another CRS is transformed to longitude and latitude."
        ))
        layout.addWidget(source)

        radio = QGroupBox("Columns in the layer")
        radio_form = QFormLayout(radio)
        self.tab3_cb_field_hba = _field_combo()
        self.tab3_cb_field_beamwidth = _field_combo()
        self.tab3_cb_field_txpower = _field_combo()
        self.tab3_cb_field_azimuth = _field_combo()
        self.tab3_cb_field_ant_gain = _field_combo()
        self.tab3_cb_field_frequency_mhz = _field_combo()
        self.tab3_cb_field_band = _field_combo()
        self.tab3_cb_field_nrb = _field_combo()
        self.tab3_cb_field_modelname = _field_combo()
        radio_rows = (
            ("Antenna height (m)", self.tab3_cb_field_hba, "Example names: HBA, antenna height. Blank uses 30 m."),
            ("Horizontal beamwidth (degrees)", self.tab3_cb_field_beamwidth, "Example names: beamwidth, HBW. Blank uses 65 degrees."),
            ("Transmit power (dBm)", self.tab3_cb_field_txpower, "Required. Example names: TxPower, power. Values are dBm, for example 43."),
            ("Azimuth (degrees)", self.tab3_cb_field_azimuth, "Required. Degrees clockwise from north."),
            ("Antenna gain (dBi)", self.tab3_cb_field_ant_gain, "Example names: antenna gain, gain. Blank uses 17 dBi."),
            ("Frequency (MHz)", self.tab3_cb_field_frequency_mhz, "Required. Megahertz, for example 1800 or 3500, not GHz."),
            ("Band", self.tab3_cb_field_band, "Optional. Each distinct band is written to its own set of rasters."),
            ("Number of PRBs", self.tab3_cb_field_nrb, "Optional. Blank uses the default PRB count below."),
            ("Propagation model", self.tab3_cb_field_modelname, "Optional. A recognized name on a cell overrides the default model."),
        )
        for label, widget, tip in radio_rows:
            widget.setToolTip(tip)
            radio_form.addRow(label, widget)
        layout.addWidget(radio)

        defaults = QGroupBox("Defaults when a cell or a column is empty")
        defaults_form = QFormLayout(defaults)
        self.tab3_cb_default_model = QComboBox()
        self.tab3_cb_default_model.setToolTip(
            "Applied to every cell whose model column is empty or uses a name this plugin does not know. "
            "When the layer has a model column, the most common recognized value is selected here."
        )
        for label, code in MODEL_CHOICES:
            self.tab3_cb_default_model.addItem(label, code)
        default_index = self.tab3_cb_default_model.findData(DEFAULT_COVERAGE_MODEL)
        if default_index >= 0:
            self.tab3_cb_default_model.setCurrentIndex(default_index)
        self.tab3_spin_default_nrb = QSpinBox()
        self.tab3_spin_default_nrb.setRange(1, 275)
        self.tab3_spin_default_nrb.setValue(100)
        self.tab3_spin_default_nrb.setSuffix(" PRBs")
        self.tab3_spin_default_nrb.setToolTip("LTE 20 MHz is about 100 PRBs. Used when the PRB column is empty.")
        self.tab3_spin_nbiot_repetition = QSpinBox()
        self.tab3_spin_nbiot_repetition.setRange(1, 128)
        self.tab3_spin_nbiot_repetition.setValue(2)
        self.tab3_spin_nbiot_repetition.setToolTip(
            "NB-IoT only. Adds 10 log10(N) dB to antenna gain when the model name contains NBIOT. "
            "A value of 2 is about 3 dB. Use 1 for LTE and 5G, or when that extra gain is not wanted."
        )
        self.tab3_spin_simul_distance = QSpinBox()
        self.tab3_spin_simul_distance.setRange(1, 100)
        self.tab3_spin_simul_distance.setValue(2)
        self.tab3_spin_simul_distance.setSuffix(" km")
        self.tab3_spin_simul_distance.setToolTip("Cells farther than this from a pixel are ignored.")
        self.tab3_spin_resolution = QSpinBox()
        self.tab3_spin_resolution.setRange(10, 500)
        self.tab3_spin_resolution.setSingleStep(10)
        self.tab3_spin_resolution.setValue(50)
        self.tab3_spin_resolution.setSuffix(" m")
        self.tab3_spin_resolution.setToolTip("Pixel size. A smaller pixel size on a wide map view creates a very large raster.")
        defaults_form.addRow("Default propagation model", self.tab3_cb_default_model)
        defaults_form.addRow("Default PRB count", self.tab3_spin_default_nrb)
        defaults_form.addRow("NB-IoT repetitions", self.tab3_spin_nbiot_repetition)
        defaults_form.addRow("Maximum distance", self.tab3_spin_simul_distance)
        defaults_form.addRow("Pixel size", self.tab3_spin_resolution)
        defaults_form.addRow(_hint(
            "A WiFi model writes one WiFi RSSI raster. Every other model writes one RSRP raster. "
            "SINR and throughput are not created. "
            "Shadow fading is random, so a second run of the same settings is close but not identical. "
            "Results are a planning estimate, not a measured survey."
        ))
        layout.addWidget(defaults)
        layout.addStretch(1)

        page = QWidget()
        page_layout = QVBoxLayout(page)
        self.tab3_detection = _hint("Select a layer. Matching radio columns and the default model are filled in automatically.")
        self.tab3_pb_compute_coverage = QPushButton("Simulate coverage for the current map view")
        self.tab3_pb_compute_coverage.setObjectName("tab3_pb_compute_coverage")
        page_layout.addWidget(_scroll(inner), 1)
        page_layout.addWidget(self.tab3_detection)
        page_layout.addWidget(self.tab3_pb_compute_coverage)
        return page

    def _build_database_tab(self):
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 4, 4, 4)

        connection = QGroupBox("MySQL connection")
        connection_form = QFormLayout(connection)
        self.db_host = QLineEdit()
        self.db_host.setPlaceholderText("hostname or IP address")
        self.db_port = QSpinBox()
        self.db_port.setRange(1, 65535)
        self.db_port.setValue(3306)
        self.db_user = QLineEdit()
        self.db_password = QLineEdit()
        self.db_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.db_password.setPlaceholderText("not stored unless Remember password is checked")
        self.db_remember = QCheckBox("Remember password in this QGIS user profile")
        self.db_database = QLineEdit()
        self.db_database.setPlaceholderText("optional when the SQL already names the database")
        connection_form.addRow("Host", self.db_host)
        connection_form.addRow("Port", self.db_port)
        connection_form.addRow("User", self.db_user)
        connection_form.addRow("Password", self.db_password)
        connection_form.addRow(self.db_remember)
        connection_form.addRow("Database", self.db_database)
        layout.addWidget(connection)

        query = QGroupBox("Query")
        query_layout = QVBoxLayout(query)
        query_layout.addWidget(_hint(
            "The sample query is specific to one inventory schema. Edit it for your own tables. "
            "Only run queries you are allowed to use. The result is saved as a temporary CSV and added to the map."
        ))
        self.db_sql = QPlainTextEdit()
        self.db_sql.setPlainText(DEFAULT_INVENTORY_SQL)
        self.db_sql.setMinimumHeight(140)
        sql_font = QFont()
        sql_font.setStyleHint(QFont.StyleHint.Monospace)
        sql_font.setFixedPitch(True)
        self.db_sql.setFont(sql_font)
        self.pb_reset_sql = QPushButton("Restore the sample query")
        self.pb_reset_sql.clicked.connect(lambda: self.db_sql.setPlainText(DEFAULT_INVENTORY_SQL))
        query_layout.addWidget(self.db_sql)
        query_layout.addWidget(self.pb_reset_sql)
        layout.addWidget(query)

        geometry = QGroupBox("Add the result to the map")
        geometry_form = QFormLayout(geometry)
        self.db_layer_name = QLineEdit("cell_inventory")
        self.db_use_geometry = QCheckBox("The result has longitude and latitude columns")
        self.db_use_geometry.setChecked(True)
        self.db_x = QLineEdit("Longitude")
        self.db_y = QLineEdit("Latitude")
        geometry_form.addRow("Layer name", self.db_layer_name)
        geometry_form.addRow(self.db_use_geometry)
        geometry_form.addRow("Longitude column", self.db_x)
        geometry_form.addRow("Latitude column", self.db_y)
        layout.addWidget(geometry)
        layout.addStretch(1)

        page = QWidget()
        page_layout = QVBoxLayout(page)
        self.db_status = _hint("Connection settings are saved in your QGIS profile. The password is saved only if you ask for that.")
        buttons = QHBoxLayout()
        self.pb_test_connection = QPushButton("Test connection")
        self.getDBTable = QPushButton("Download and add to the map")
        self.getDBTable.setObjectName("getDBTable")
        buttons.addWidget(self.pb_test_connection)
        buttons.addWidget(self.getDBTable, 1)
        page_layout.addWidget(_scroll(inner), 1)
        page_layout.addWidget(self.db_status)
        page_layout.addLayout(buttons)
        return page

    def _connect_option_toggles(self):
        self.op_beamwidth.toggled.connect(self._sync_site_options)
        self.op_antennasize.toggled.connect(self._sync_site_options)
        self.op_technology.toggled.connect(self._sync_site_options)
        self.op_bands.toggled.connect(self._sync_site_options)
        self.db_use_geometry.toggled.connect(self._sync_geometry_fields)

    def _sync_site_options(self):
        use_bands = self.op_bands.isChecked()
        self.cb_bands.setEnabled(use_bands)
        self.op_beamwidth.setEnabled(not use_bands)
        self.op_antennasize.setEnabled(not use_bands)
        if use_bands:
            self.cb_beamwidth.setEnabled(False)
            self.cb_antennasize_param.setEnabled(False)
            self.sb_beamwidth.setEnabled(True)
            self.sb_size.setEnabled(True)
        else:
            use_beamwidth = self.op_beamwidth.isChecked()
            self.cb_beamwidth.setEnabled(use_beamwidth)
            self.sb_beamwidth.setEnabled(not use_beamwidth)
            use_length = self.op_antennasize.isChecked()
            self.cb_antennasize_param.setEnabled(use_length)
            self.sb_size.setEnabled(not use_length)
        self.cb_technology.setEnabled(self.op_technology.isChecked())

    def _open_help(self):
        path = os.path.join(os.path.dirname(__file__), "help", "index.html")
        if not os.path.isfile(path):
            QMessageBox.warning(self, "RANStudio", "The help file was not found:\n{0}".format(path))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _sync_geometry_fields(self):
        enabled = self.db_use_geometry.isChecked()
        self.db_x.setEnabled(enabled)
        self.db_y.setEnabled(enabled)

    def set_site_status(self, text):
        self.site_detection.setText(text)

    def set_coverage_status(self, text):
        self.tab3_detection.setText(text)

    def set_database_enabled(self, enabled, reason):
        self.pb_test_connection.setEnabled(enabled)
        self.getDBTable.setEnabled(enabled)
        if reason:
            self.db_status.setText(reason)

    def selected_default_model(self):
        code = self.tab3_cb_default_model.currentData()
        return code or DEFAULT_COVERAGE_MODEL

    def set_default_model(self, code):
        index = self.tab3_cb_default_model.findData(code)
        if index >= 0:
            self.tab3_cb_default_model.setCurrentIndex(index)

    def database_settings(self):
        return {
            "host": self.db_host.text().strip(),
            "port": int(self.db_port.value()),
            "user": self.db_user.text().strip(),
            "password": self.db_password.text(),
            "remember_password": self.db_remember.isChecked(),
            "database": self.db_database.text().strip(),
            "sql": self.db_sql.toPlainText().strip(),
            "x_field": self.db_x.text().strip(),
            "y_field": self.db_y.text().strip(),
            "use_geometry": self.db_use_geometry.isChecked(),
            "layer_name": self.db_layer_name.text().strip() or "cell_inventory",
        }

    def save_database_settings(self):
        settings = self.database_settings()
        store = QSettings()
        store.beginGroup(SETTINGS_GROUP)
        store.setValue("db/host", settings["host"])
        store.setValue("db/port", settings["port"])
        store.setValue("db/user", settings["user"])
        store.setValue("db/database", settings["database"])
        store.setValue("db/sql", settings["sql"])
        store.setValue("db/x_field", settings["x_field"])
        store.setValue("db/y_field", settings["y_field"])
        store.setValue("db/use_geometry", settings["use_geometry"])
        store.setValue("db/layer_name", settings["layer_name"])
        store.setValue("db/remember_password", settings["remember_password"])
        if settings["remember_password"]:
            store.setValue("db/password", settings["password"])
        else:
            store.remove("db/password")
        store.endGroup()

    def _load_database_settings(self):
        store = QSettings()
        store.beginGroup(SETTINGS_GROUP)
        host = store.value("db/host", "")
        port = store.value("db/port", 3306)
        user = store.value("db/user", "")
        database = store.value("db/database", "")
        sql = store.value("db/sql", "")
        x_field = store.value("db/x_field", "Longitude")
        y_field = store.value("db/y_field", "Latitude")
        use_geometry = store.value("db/use_geometry", True)
        layer_name = store.value("db/layer_name", "cell_inventory")
        remember = store.value("db/remember_password", False)
        password = store.value("db/password", "") if _as_bool(remember) else ""
        store.endGroup()

        if host:
            self.db_host.setText(str(host))
        try:
            self.db_port.setValue(int(port))
        except (TypeError, ValueError):
            self.db_port.setValue(3306)
        if user:
            self.db_user.setText(str(user))
        if database:
            self.db_database.setText(str(database))
        if sql:
            self.db_sql.setPlainText(str(sql))
        if x_field:
            self.db_x.setText(str(x_field))
        if y_field:
            self.db_y.setText(str(y_field))
        self.db_use_geometry.setChecked(_as_bool(use_geometry))
        if layer_name:
            self.db_layer_name.setText(str(layer_name))
        self.db_remember.setChecked(_as_bool(remember))
        if password:
            self.db_password.setText(str(password))


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}
