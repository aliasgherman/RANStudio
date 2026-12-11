# -*- coding: utf-8 -*-
"""Shared settings for RANStudio.

Database passwords are not stored here. Users enter a connection in the
Database tab, and QGIS keeps it in the user profile only when requested.

This program is free software; you can redistribute it and/or modify it
under the terms of the GNU General Public License as published by the
Free Software Foundation; either version 2 of the License, or (at your
option) any later version.
"""

DISTOFFSET = (
    10  # metres added per technology so stacked sector layers can be told apart
)
APPVERSION = "1.3.2"

# Example only. Replace it with a SELECT against a database you are allowed to use.
# Latitude and Longitude are the names the Database tab looks for by default.
DEFAULT_INVENTORY_SQL = """SELECT
    site_id,
    cell_name,
    latitude AS Latitude,
    longitude AS Longitude,
    azimuth,
    beamwidth,
    band,
    technology
FROM cells"""

SETTINGS_GROUP = "TelecomSiteCreator"
