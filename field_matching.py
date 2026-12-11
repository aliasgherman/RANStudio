# -*- coding: utf-8 -*-
"""Column detection and propagation-model names for RANStudio.

This program is free software; you can redistribute it and/or modify it
under the terms of the GNU General Public License as published by the
Free Software Foundation; either version 2 of the License, or (at your
option) any later version.
"""

from typing import Dict, Iterable, List, Optional, Sequence, Tuple
import math
import re

# Human label, internal model code used by the coverage engine.
MODEL_CHOICES: Sequence[Tuple[str, str]] = (
    ("3GPP urban macro, line of sight", "3GPP_UMA_LOS"),
    ("3GPP urban macro, non line of sight", "3GPP_UMA_NLOS"),
    ("3GPP urban micro, line of sight", "3GPP_UMI_LOS"),
    ("3GPP urban micro, non line of sight", "3GPP_UMI_NLOS"),
    ("NB-IoT urban macro, line of sight", "NBIOT_UMA_LOS"),
    ("NB-IoT urban macro, non line of sight", "NBIOT_UMA_NLOS"),
    ("Free-space path loss", "FREE_SPACE_PATH_LOSS"),
    ("Okumura-Hata urban", "OKUMURA_HATA_URBAN"),
    ("WiFi", "WIFI"),
)

DEFAULT_COVERAGE_MODEL = "3GPP_UMA_NLOS"

_MODEL_ALIASES = {
    "3GPP_UMA_LOS": "3GPP_UMA_LOS",
    "UMA_LOS": "3GPP_UMA_LOS",
    "3GPP_UMA_NLOS": "3GPP_UMA_NLOS",
    "UMA_NLOS": "3GPP_UMA_NLOS",
    "3GPP_UMI_LOS": "3GPP_UMI_LOS",
    "UMI_LOS": "3GPP_UMI_LOS",
    "3GPP_UMI_NLOS": "3GPP_UMI_NLOS",
    "UMI_NLOS": "3GPP_UMI_NLOS",
    "NBIOT_UMA_LOS": "NBIOT_UMA_LOS",
    "NB_IOT_UMA_LOS": "NBIOT_UMA_LOS",
    "NBIOT_LOS": "NBIOT_UMA_LOS",
    "NBIOT_UMA_NLOS": "NBIOT_UMA_NLOS",
    "NB_IOT_UMA_NLOS": "NBIOT_UMA_NLOS",
    "NBIOT_NLOS": "NBIOT_UMA_NLOS",
    "FREE_SPACE_PATH_LOSS": "FREE_SPACE_PATH_LOSS",
    "FREESPACE_PATH_LOSS": "FREE_SPACE_PATH_LOSS",
    "FSPL": "FREE_SPACE_PATH_LOSS",
    "FREE_SPACE": "FREE_SPACE_PATH_LOSS",
    "OKUMURA_HATA_URBAN": "OKUMURA_HATA_URBAN",
    "OKUMURA_HATA": "OKUMURA_HATA_URBAN",
    "OKUMURAHATA": "OKUMURA_HATA_URBAN",
    "HATA": "OKUMURA_HATA_URBAN",
    "OKUMURA": "OKUMURA_HATA_URBAN",
    "WIFI": "WIFI",
    "WI_FI": "WIFI",
    "WLAN": "WIFI",
    "WIFI_RSSI": "WIFI",
    "WIFI_SIMULATION": "WIFI",
}


def _norm(name: str) -> str:
    return "".join(ch for ch in str(name).lower() if ch.isalnum())


def _score(field_norm: str, exact: Iterable[str], prefixes: Iterable[str]) -> int:
    if not field_norm:
        return 0
    if field_norm in exact:
        return 100
    best = 0
    for prefix in prefixes:
        if not prefix:
            continue
        if field_norm == prefix:
            best = max(best, 100)
        elif field_norm.startswith(prefix):
            best = max(best, 90)
    return best


def detect_fields(field_names: Sequence[str], specs: Dict[str, Dict[str, Iterable[str]]]) -> Dict[str, Optional[str]]:
    """Pick at most one column per role.

    Longer column names win ties so ``siteid`` is preferred over ``site``
    when both match. A column is never assigned to two roles.
    """
    scored: List[Tuple[int, str, str]] = []
    for role, spec in specs.items():
        exact = {_norm(item) for item in spec.get("exact", ())}
        prefixes = tuple(_norm(item) for item in spec.get("prefixes", ()) if _norm(item))
        for name in field_names:
            score = _score(_norm(name), exact, prefixes)
            if score:
                scored.append((score, role, name))
    scored.sort(key=lambda item: (-item[0], -len(_norm(item[2])), item[2].lower()))
    found = {role: None for role in specs}
    used_roles = set()
    used_fields = set()
    for _score_value, role, name in scored:
        if role in used_roles or name in used_fields:
            continue
        used_roles.add(role)
        used_fields.add(name)
        found[role] = name
    return found


def normalize_model(value: object) -> Optional[str]:
    """Return a known coverage-model code, or None when the value is blank or unknown."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "nan", "na"}:
        return None
    token = "".join(ch if ch.isalnum() else "_" for ch in text.upper())
    while "__" in token:
        token = token.replace("__", "_")
    token = token.strip("_")
    return _MODEL_ALIASES.get(token)


def model_label(code: str) -> str:
    for label, model_code in MODEL_CHOICES:
        if model_code == code:
            return label
    return code


SITE_FIELD_SPECS: Dict[str, Dict[str, Iterable[str]]] = {
    "latitude": {
        "exact": ("lat", "latitude", "latdeg", "latwgs84", "latitudewgs84", "ycoord"),
        "prefixes": ("latitude", "latdeg", "latwgs"),
    },
    "longitude": {
        "exact": ("lon", "lng", "long", "longitude", "londeg", "lonwgs84", "longitudewgs84", "xcoord"),
        "prefixes": ("longitude", "londeg", "lonwgs"),
    },
    "azimuth": {
        "exact": ("az", "azimuth", "azimuthdeg", "direction", "antennaazimuth", "antazimuth"),
        "prefixes": ("azimuth", "antennaazimuth", "direction"),
    },
    "beamwidth": {
        "exact": ("hbw", "hbwd", "beamwidth", "beamwidthdeg", "hbeamwidth", "horizontalbeamwidth"),
        "prefixes": ("beamwidth", "hbeamwidth", "horizontalbeam"),
    },
    "technology": {
        "exact": ("tech", "rat", "technology", "generation", "radiotechnology", "systemtype"),
        "prefixes": ("technology", "radiotechnology"),
    },
    "antennasize": {
        "exact": ("distance", "distancem", "antennasize", "sectorlength", "cellradius", "sectorradius"),
        "prefixes": ("distance", "antennasize", "sectorlength", "cellradius", "sectorradius"),
    },
    "siteid": {
        "exact": ("site", "siteid", "sitename", "sitecode", "sitecodefc", "nename", "btsid", "btsname"),
        "prefixes": ("siteid", "sitename", "sitecode", "btsname", "nename"),
    },
    "bands": {
        "exact": ("bands", "band", "bandname", "frequencyband", "freqband"),
        "prefixes": ("bands", "bandname"),
    },
}


def canonical_band(value):
    """One key for a band name, so L08 and l08 are the same band."""
    if value is None:
        return ""
    return str(value).strip().lower()


def band_identity(value):
    """Split a band name into band number, carrier layer, and technology prefix.

    L21_F2 is band 21, layer 2. The F suffix is the carrier, not the band.
    L18_F1, G18_F1, and I18_F1 share the same band number and layer.
    """
    text = canonical_band(value)
    if not text:
        return None
    prefix_match = re.match(r"[a-z]+", text)
    prefix = prefix_match.group(0) if prefix_match else ""
    numbers = re.findall(r"\d+", text)
    if not numbers:
        return None
    layer_match = re.search(r"f(\d+)", text)
    layer = int(layer_match.group(1)) if layer_match else 0
    return (int(numbers[0]), layer, prefix, text)


def band_sort_key(value):
    """Sort by band number, then carrier layer, then technology prefix.

    L08_F1 comes before L18_F1, which comes before L21_F1, which comes
    before L21_F2, which comes before L26_F1. The carrier suffix is not
    the sort key on its own.
    """
    identity = band_identity(value)
    if identity is None:
        return (1, 0, 0, "", canonical_band(value))
    band_number, layer, prefix, text = identity
    return (0, band_number, layer, prefix, text)


def tip_width_m(length_m, beamwidth_deg):
    """Ground width, in metres, across the sector arc."""
    half = math.radians(float(beamwidth_deg)) / 2.0
    return 2.0 * float(length_m) * math.sin(half)


def _sector_bases(base_beamwidth, base_length):
    try:
        beamwidth = float(base_beamwidth)
    except (TypeError, ValueError):
        beamwidth = 65.0
    try:
        length = float(base_length)
    except (TypeError, ValueError):
        length = 100.0
    if beamwidth <= 0:
        beamwidth = 65.0
    if length <= 0:
        length = 100.0
    if beamwidth > 360:
        beamwidth = 360.0
    return beamwidth, length


def _beam_for_tip(length, tip, floor_bw, ceiling_bw):
    """Angle whose arc is as close as possible to tip, inside the floor and ceiling."""
    if length <= 0:
        return floor_bw
    ratio = float(tip) / (2.0 * float(length))
    low = math.sin(math.radians(max(floor_bw, 1.0)) / 2.0)
    high = math.sin(math.radians(min(ceiling_bw, 170.0)) / 2.0)
    ratio = min(high, max(low, ratio))
    ratio = min(0.999, ratio)
    return math.degrees(2.0 * math.asin(ratio))


def band_size_table(band_values, base_beamwidth, base_length):
    """Map every distinct band to one beamwidth and one length.

    The band number decides the order: L08, then L18, then L21, then L26.
    The carrier layer is only a step inside that gap, so L21_F1 is longer
    and narrower than L21_F2, and L26 is shorter and wider than both.
    L18_F1 and G18_F1 share one size. The fixed length is the longest
    sector. The fixed beamwidth is the widest sector.
    """
    names = sorted(
        {canonical_band(value) for value in band_values if canonical_band(value)},
        key=band_sort_key,
    )
    if not names:
        return {}
    ceiling_bw, full_length = _sector_bases(base_beamwidth, base_length)
    if len(names) == 1:
        return {names[0]: (ceiling_bw, full_length)}

    grouped = []
    plain = []
    for name in names:
        identity = band_identity(name)
        if identity is None:
            plain.append(name)
        else:
            band_number, layer, _prefix, _text = identity
            grouped.append((band_number, layer, name))

    band_numbers = sorted({band_number for band_number, _layer, _name in grouped})
    layers_for_band = {}
    for band_number, layer, _name in grouped:
        layers_for_band.setdefault(band_number, [])
        if layer not in layers_for_band[band_number]:
            layers_for_band[band_number].append(layer)
    for band_number in layers_for_band:
        layers_for_band[band_number].sort()

    floor_bw = min(ceiling_bw, max(14.0, round(ceiling_bw * 0.22)))
    if ceiling_bw - floor_bw < 6:
        floor_bw = max(8.0, ceiling_bw - 6.0)
    short_length = max(40.0, full_length * 0.45)
    band_count = len(band_numbers)

    anchors = {}
    if band_count:
        length = full_length
        beam = floor_bw
        tip = tip_width_m(length, beam)
        anchors[band_numbers[0]] = (beam, length, tip)
        for index in range(1, band_count):
            fraction = index / float(band_count - 1)
            length = full_length + (short_length - full_length) * fraction
            grown_tip = tip * 1.22
            beam = _beam_for_tip(length, grown_tip, floor_bw, ceiling_bw)
            previous_beam = anchors[band_numbers[index - 1]][0]
            beam = max(beam, min(ceiling_bw, previous_beam + 6.0))
            if index == band_count - 1:
                beam = ceiling_bw
                length = short_length
            tip = tip_width_m(length, beam)
            anchors[band_numbers[index]] = (beam, length, tip)

    identity_order = []
    identity_names = {}
    for name in names:
        identity = band_identity(name)
        key = (identity[0], identity[1]) if identity else ("text", name)
        if key not in identity_names:
            identity_order.append(key)
            identity_names[key] = []
        identity_names[key].append(name)

    drafted = []
    for key in identity_order:
        if key[0] == "text" or key[0] not in anchors:
            drafted.append([key, ceiling_bw, short_length])
            continue
        band_number, layer = key
        beam, length, _tip = anchors[band_number]
        layers = layers_for_band[band_number]
        slot = layers.index(layer)
        if len(layers) > 1 and slot > 0:
            band_index = band_numbers.index(band_number)
            if band_index + 1 < band_count:
                next_beam, next_length, _next_tip = anchors[band_numbers[band_index + 1]]
            else:
                next_beam, next_length = ceiling_bw, short_length
            blend = (slot / float(len(layers))) * 0.75
            beam = beam + (next_beam - beam) * blend
            length = length + (next_length - length) * blend
        drafted.append([key, beam, length])

    shown_beams = []
    for index, (_key, beam, _length) in enumerate(drafted):
        if index == len(drafted) - 1:
            shown_beams.append(float(ceiling_bw))
        else:
            shown = float(int(round(beam)))
            shown = min(ceiling_bw - 1.0, max(floor_bw, shown))
            shown_beams.append(shown)
    original = list(shown_beams)
    for index in range(len(shown_beams) - 2, -1, -1):
        if original[index] == original[index + 1] and original[index + 1] - 1.0 >= floor_bw:
            shown_beams[index] = original[index + 1] - 1.0

    result = {}
    for (key, _beam, length), shown in zip(drafted, shown_beams):
        for name in identity_names[key]:
            result[name] = (float(shown), length)
    return result

COVERAGE_FIELD_SPECS: Dict[str, Dict[str, Iterable[str]]] = {
    "hba": {
        "exact": ("hba", "hbam", "height", "antennaheight", "antheight", "antheightm", "siteheight", "antennaht"),
        "prefixes": ("antennaheight", "antheight", "siteheight"),
    },
    "beamwidth": {
        "exact": ("hbw", "hbwd", "beamwidth", "beamwidthdeg", "hbeamwidth", "horizontalbeamwidth"),
        "prefixes": ("beamwidth", "hbeamwidth", "horizontalbeam"),
    },
    "txpower": {
        "exact": ("power", "txpower", "txpowerdbm", "txpwr", "powerdbm", "eirp", "rspower", "transmitpower"),
        "prefixes": ("txpower", "transmitpower", "powerdbm"),
    },
    "azimuth": {
        "exact": ("az", "azimuth", "azimuthdeg", "direction", "antennaazimuth"),
        "prefixes": ("azimuth", "antennaazimuth", "direction"),
    },
    "gain": {
        "exact": ("gain", "gaindbi", "antennagain", "antgain", "antennagaingdbi"),
        "prefixes": ("antennagain", "antgain", "gaindbi"),
    },
    "frequency": {
        "exact": ("freq", "frequency", "frequencymhz", "freqmhz", "dlfreq", "dlfrequencymhz", "downlinkfrequency"),
        "prefixes": ("frequency", "frequencymhz", "freqmhz", "downlinkfrequency", "dlfrequency"),
    },
    "band": {
        "exact": ("band", "bandname", "frequencyband", "freqband", "lteband", "nrband", "carrier", "operatingband"),
        "prefixes": ("bandname", "frequencyband", "operatingband", "freqband"),
    },
    "nrb": {
        "exact": ("nrb", "nprb", "prb", "prbs", "numprb", "nprbs", "prbcount", "numberofprb", "bandwidthprb"),
        "prefixes": ("numberofprb", "prbcount", "bandwidthprb"),
    },
    "model": {
        "exact": ("model", "modelname", "propmodel", "propagationmodel", "pathlossmodel", "predictionmodel"),
        "prefixes": ("modelname", "propmodel", "propagationmodel", "pathlossmodel", "predictionmodel"),
    },
}
