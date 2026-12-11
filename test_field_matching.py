# -*- coding: utf-8 -*-
"""Unit tests for column detection and model names. Run: python -m unittest test_field_matching"""

import unittest

from field_matching import (
    COVERAGE_FIELD_SPECS,
    DEFAULT_COVERAGE_MODEL,
    SITE_FIELD_SPECS,
    detect_fields,
    model_label,
    normalize_model,
)


class FieldMatchingTests(unittest.TestCase):
    def test_site_columns_are_detected_from_common_names(self):
        found = detect_fields(
            ["SiteID", "Latitude", "Longitude", "Azimuth", "Beamwidth", "Technology", "Distance"],
            SITE_FIELD_SPECS,
        )
        self.assertEqual(found["siteid"], "SiteID")
        self.assertEqual(found["latitude"], "Latitude")
        self.assertEqual(found["longitude"], "Longitude")
        self.assertEqual(found["azimuth"], "Azimuth")
        self.assertEqual(found["beamwidth"], "Beamwidth")
        self.assertEqual(found["technology"], "Technology")
        self.assertEqual(found["antennasize"], "Distance")

    def test_bands_column_prefers_bands_over_band(self):
        found = detect_fields(["band", "BANDS", "Beamwidth"], SITE_FIELD_SPECS)
        self.assertEqual(found["bands"], "BANDS")
        self.assertEqual(found["beamwidth"], "Beamwidth")

    def test_nested_fans_make_the_first_band_the_longest(self):
        from field_matching import band_size_table, band_sort_key, tip_width_m

        table = band_size_table(["L21", "L08", "L18", "L08"], 65, 210)
        l08_bw, l08_len = table["l08"]
        l18_bw, l18_len = table["l18"]
        l21_bw, l21_len = table["l21"]
        self.assertEqual(l08_len, 210)
        self.assertGreater(l08_len, l18_len)
        self.assertGreater(l18_len, l21_len)
        self.assertLess(l08_bw, l18_bw)
        self.assertLess(l18_bw, l21_bw)
        self.assertLess(tip_width_m(l08_len, l08_bw), tip_width_m(l18_len, l18_bw))
        self.assertLess(tip_width_m(l18_len, l18_bw), tip_width_m(l21_len, l21_bw))
        self.assertLess(band_sort_key("L08"), band_sort_key("L18"))
        again = band_size_table(["L08", "L21", "L18"], 65, 210)
        self.assertEqual(again, table)
        only = band_size_table(["L08"], 65, 210)
        self.assertEqual(only["l08"], (65, 210))
        many = ["B{0:02d}".format(index) for index in range(1, 11)]
        wide = band_size_table(many, 65, 210)
        angles = [wide[name][0] for name in sorted(wide, key=band_sort_key)]
        self.assertGreater(min(angles), 8)
        self.assertEqual(angles[-1], 65)
        self.assertLess(angles[0], angles[-1])
        self.assertGreater(len(set(angles)), 1)
        inventory = ["L21_F2", "L26_F1", "L21_F1", "L18_F1", "L08_F1", "G18_F1", "N258_F8"]
        sized = band_size_table(inventory, 65, 210)
        self.assertEqual(sized["l18_f1"], sized["g18_f1"])
        self.assertLess(sized["l08_f1"][0], sized["l18_f1"][0])
        self.assertLess(sized["l18_f1"][0], sized["l21_f1"][0])
        self.assertLess(sized["l21_f1"][0], sized["l21_f2"][0])
        self.assertLess(sized["l21_f2"][0], sized["l26_f1"][0])
        self.assertGreater(sized["l08_f1"][1], sized["l18_f1"][1])
        self.assertGreater(sized["l21_f1"][1], sized["l21_f2"][1])
        self.assertGreaterEqual(sized["l18_f1"][0] - sized["l08_f1"][0], 4)
        self.assertLess(band_sort_key("L21_F1"), band_sort_key("L21_F2"))
        self.assertLess(band_sort_key("L21_F2"), band_sort_key("L26_F1"))

    def test_bandwidth_is_not_used_as_the_band_column(self):
        found = detect_fields(["Beamwidth"], COVERAGE_FIELD_SPECS)
        self.assertEqual(found["beamwidth"], "Beamwidth")
        self.assertIsNone(found["band"])

    def test_band_and_frequency_stay_distinct(self):
        found = detect_fields(["freqband", "Frequency_MHz"], COVERAGE_FIELD_SPECS)
        self.assertEqual(found["band"], "freqband")
        self.assertEqual(found["frequency"], "Frequency_MHz")

    def test_longer_site_id_wins_over_a_short_exact_match(self):
        found = detect_fields(["site", "SITECODEFC"], SITE_FIELD_SPECS)
        self.assertEqual(found["siteid"], "SITECODEFC")

    def test_coverage_radio_columns(self):
        found = detect_fields(
            ["HBA", "HBW", "TxPower", "Azimuth", "AntennaGain", "Freq_MHz", "Band", "nPRB", "ModelName"],
            COVERAGE_FIELD_SPECS,
        )
        self.assertEqual(found["hba"], "HBA")
        self.assertEqual(found["beamwidth"], "HBW")
        self.assertEqual(found["txpower"], "TxPower")
        self.assertEqual(found["gain"], "AntennaGain")
        self.assertEqual(found["frequency"], "Freq_MHz")
        self.assertEqual(found["band"], "Band")
        self.assertEqual(found["nrb"], "nPRB")
        self.assertEqual(found["model"], "ModelName")

    def test_model_aliases(self):
        self.assertEqual(normalize_model("3GPP UMA NLOS"), "3GPP_UMA_NLOS")
        self.assertEqual(normalize_model("fspl"), "FREE_SPACE_PATH_LOSS")
        self.assertEqual(normalize_model("Okumura-Hata"), "OKUMURA_HATA_URBAN")
        self.assertEqual(normalize_model("NB-IoT UMA LOS"), "NBIOT_UMA_LOS")
        self.assertEqual(normalize_model("WiFi"), "WIFI")
        self.assertEqual(normalize_model("wi-fi"), "WIFI")
        self.assertIsNone(normalize_model(""))
        self.assertIsNone(normalize_model(None))
        self.assertIsNone(normalize_model("not-a-model"))
        self.assertEqual(normalize_model(DEFAULT_COVERAGE_MODEL), DEFAULT_COVERAGE_MODEL)
        self.assertIn("urban macro", model_label(DEFAULT_COVERAGE_MODEL))


if __name__ == "__main__":
    unittest.main()
