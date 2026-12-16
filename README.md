# RANStudio

This plugin was created as internal project at Vodafone Qatar to automatically create site fans using our internal database. The tool evolved to perform quick coverage simulations where Atoll might be a bit too much. 

QGIS plugin for radio planning. It draws sector polygons from a table and can simulate cellular RSRP or WiFi RSSI on the map area you are looking at.

The window has three tabs:

1. **Create sites** draws one sector polygon per row from latitude, longitude, and azimuth.
2. **Coverage simulation** builds an RSRP raster for cellular models, or a WiFi RSSI raster when the WiFi model is selected.
3. **Database** downloads a table from a MySQL server you connect to yourself. This tab is optional.

Coverage results are a planning estimate. They are not a drive test and they do not replace a planning tool.

## Features

- Sector polygons for 2G, 3G, 4G, and 5G from decimal-degree coordinates and an azimuth.
- One global length and one global beamwidth per band. `L08` is longer and narrower than `L18`, then `L21`, then `L26`. A carrier such as `L21_F2` sits between `L21_F1` and the next band number. The same band text is the same size at every site.
- Wide sectors are drawn first. Narrower, longer sectors are drawn on top.
- Column names are filled in when they match common radio fields. Text columns are accepted when the values are numeric.
- Coverage models: 3GPP urban macro and urban micro, NB-IoT urban macro, free-space path loss, Okumura-Hata urban, and WiFi. The WiFi model uses ITU-R P.1238 and writes RSSI. The other models write RSRP. The most common recognized model in the layer is selected as the default.
- Warnings for missing columns, coordinates outside the valid range, a frequency that looks like gigahertz, and a map view that would make too large a raster.
- Optional MySQL download. The host, user, and password are entered in the window. Nothing in this repository stores them.

## Requirements

| Requirement | Needed for |
|---|---|
| QGIS 3.22 or newer | The whole plugin |
| NumPy and GDAL | Already included with QGIS. Used by coverage simulation |
| `sqlalchemy` and `pymysql` | Database tab only |

Create sites and coverage simulation do not need the database packages.

## Install

From the [QGIS plugin repository](https://plugins.qgis.org/), search for **RANStudio**

To install from this repository before that:

1. Download the repository as a ZIP, or clone it.
2. The ZIP that QGIS installs must contain one folder, and `metadata.txt` must be inside that folder. A GitHub "Download ZIP" already has that shape when this repository is the plugin root.
3. In QGIS choose **Plugins → Manage and Install Plugins → Install from ZIP**.

### Database packages [For getting database from internal servers]

From the QGIS Python Console:

```python
import subprocess
import sys
subprocess.check_call([sys.executable, "-m", "pip", "install", "sqlalchemy", "pymysql"])
```

Disable and enable the plugin after the install.

## Create sites

Choose a vector layer, or use **Use the layer selected in the Layers panel**.

Latitude and longitude must be decimal degrees, for example `25.2854` and `51.5310`. Values outside −90 to 90 and −180 to 180 are skipped, and the window says how many were skipped. Azimuth is degrees clockwise from north.

Outputs, in a new group in the Layers panel:

- **Site sectors (all)** for every row
- **Site sectors (technology)** when a technology column is used
- **Site labels**, one point per site id

Fixed sector length defaults to 100 m. Fixed beamwidth defaults to 65 degrees. Those two values are the longest sector and the widest sector when band sizing is on. The length and beamwidth columns are not used while band sizing is on.

Band names are read from a column such as `BAND` or `BANDS`. The number after the technology letter is the band. `F1` and `F2` are carrier layers. Order, from longest and narrowest to shorter and wider:

`L08_F1`, `L18_F1`, `L21_F1`, `L21_F2`, `L26_F1`

`L18_F1` and `G18_F1` are the same size, because they are the same band number and the same carrier. Cells whose band text is identical share one size. Two cell names that both store `L21_F1` are drawn as one size.

With a fixed length of 210 m and a fixed beamwidth of 65°, a full inventory that contains those five bands is about:

| Band | Length | Beamwidth |
|---|---|---|
| L08_F1 | 204 m | 16° |
| L18_F1 | 171 m | 30° |
| L21_F1 | 161 m | 36° |
| L21_F2 | 154 m | 41° |
| L26_F1 | 144 m | 50° |

The message after creation lists the sizes for the layer you actually used. The fixed beamwidth is the ceiling. Band numbers that reach it stay at that angle.

## Coverage simulation

Zoom to the area first. The raster covers the current map view.

Point layers are used as the transmitter location. Polygon layers are simulated from the centroid. A layer in another CRS is transformed to EPSG:4326.

Azimuth, transmit power, and frequency are required. Frequency is megahertz (`1800` or `2400`, not `1.8` or `2.4`). Antenna height defaults to 30 m, beamwidth to 65 degrees, and antenna gain to 17 dBi. The plugin asks before it fills those defaults. NB-IoT repetitions add `10 log10(N)` dB only when the model name is an NB-IoT model.

Choose **WiFi** as the default model, or put `WiFi` in the model column, to simulate WiFi. That model uses the ITU-R indoor formula and writes one RSSI raster per band. It does not split power across resource blocks. Every other model writes one RSRP raster per band. SINR and throughput rasters are not created.

A run above about 1.2 million pixels asks you to continue. A run above 8 million pixels is refused. Pixels with no coverage are transparent. Shadow fading is random, so two runs are close but not identical.

## Database

Enter the host, user, and password for a MySQL server you are allowed to use. The password is saved in your QGIS user profile only when **Remember password** is checked.

The SQL box starts with a generic `SELECT` from a table named `cells`. Replace it. Longitude and latitude column names default to `Longitude` and `Latitude`. If those columns are missing, the table is still added, without points.

Test the connection before downloading a large table.

## Fields

`help/index.html` is the field guide: names the plugin recognizes, units, and the meaning of each column. The **Help** button in the plugin opens that page.

Create sites looks for latitude, longitude, azimuth, site id, technology, sector length, beamwidth, and band. Coverage looks for azimuth, transmit power, frequency in MHz, antenna height, beamwidth, antenna gain, band, PRB count, and propagation model.

## Developer

Ali Asgher Mansoor Habiby

Contact: [www.linkedin.com/in/aamhabiby](https://www.linkedin.com/in/aamhabiby)

Questions and bugs: [GitHub issues](https://github.com/aliasgherman/RANStudio/issues)

## License

GNU General Public License, version 2 or any later version. See [LICENSE](LICENSE).

QGIS itself is GPL-2, so plugins published on [plugins.qgis.org](https://plugins.qgis.org/) use a GPL-2-compatible license. This plugin is GPL-2.0-or-later.

## Tests

Column detection and band sizing do not need QGIS:

```text
python -m unittest test_field_matching.py
```

## Repository layout

```text
metadata.txt          Plugin identity for QGIS
LICENSE               GPL-2.0-or-later
README.md             This page
__init__.py           Plugin entry point
icon.png              Plugin icon
help/index.html       Field guide opened by the Help button
site_c_aam.py         Create sites, coverage, and database tools
site_c_aam_dialog.py  The three-tab window
field_matching.py     Column detection and band sizes
constants.py          Version and the example SQL
test_field_matching.py
```

To upload a new version to the QGIS plugin repository, zip this folder so `metadata.txt` and `LICENSE` are inside the top folder of the zip, not loose beside it. Do not include `__pycache__`. The source in that zip should match this repository.

## Changelog

### 1.3.3

- Added QGIS 4 compatibility

### 1.3.2

- Qt6 compatibility checks 

### 1.3.0

- The plugin is named RANStudio.
- WiFi is a propagation model. It writes an RSSI raster from the ITU-R P.1238 indoor formula.
- Cellular models write an RSRP raster only.

### 1.2.0

- Band length and beamwidth are one pair of numbers for the whole layer, ordered by band number and then by carrier layer.
- A longer band has a narrower arc. `L21_F2` is a step between `L21_F1` and `L26_F1`.
- Help page lists the expected fields, their formats, and what they mean.
- The example database query is generic. No host, user, or password is stored in the source.

### 1.1.0

- Optional band column nests sectors that share a direction.
- Replaced the plugin icon.

### 1.0.0

- Rebuilt the window into Create sites, Coverage simulation, and Database.
- Removed the LTE intra-frequency neighbor tool.
- Detect columns from the selected layer and select a default propagation model.
- Warn about missing columns, bad coordinates, a frequency that looks like gigahertz, and a map view that is too large.
- Group the outputs and leave only the RSRP raster turned on.
- Move the database login into the window.
