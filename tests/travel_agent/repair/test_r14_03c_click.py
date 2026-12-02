from collections import OrderedDict
from unittest import TestCase
from unittest.mock import patch

from backend import map_sdk, structured_tasks


class ClickSelectionTests(TestCase):
    def test_reverse_proxy_only_accepts_one_bounded_gcj02_position(self):
        params = dict(radius="500", extensions="base", location="106.674254,26.618778")
        self.assertEqual(map_sdk.reverse_coordinates(params), (106.674254, 26.618778))
        for location in ("181,26", "106,91", "106,26|106,27", "nan,26"):
            self.assertIsNone(map_sdk.reverse_coordinates({**params, "location":location}))
        self.assertIsNone(map_sdk.reverse_coordinates({**params, "batch":"true"}))
        self.assertEqual(map_sdk.forward(None, map_sdk.REVERSE_PATH, params, "").status_code, 404)

    def test_confirmed_click_survives_cache_loss_and_cannot_claim_poi_identity(self):
        point = dict(point_id="amap:click:106674254_26618778", source="amap_click", coordinate_system="GCJ02",
                     label="测试地址", address="测试地址", longitude=106.674254, latitude=26.618778)
        selection = dict(origin=point, destination=None)
        with patch.object(map_sdk, "_poi_points", OrderedDict()):
            map_sdk.remember_click((point["longitude"], point["latitude"]),
                                   {"status":"1", "regeocode":{"formatted_address":point["address"]}})
            self.assertEqual(structured_tasks.validate_map_selection(selection)["origin"], point)
            map_sdk._poi_points.clear()
            with self.assertRaises(ValueError):
                structured_tasks.validate_map_selection(selection)
            previous = dict(origin={**point, "confirmed_at":"2026-12-02"})
            self.assertEqual(structured_tasks.validate_map_selection(selection, previous)["origin"], point)
            for change in ({"provider_id":"TEST"}, {"source":"amap_poi"}, {"address":"改写"}, {"longitude":107}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    structured_tasks.validate_map_selection({**selection, "origin":{**point, **change}}, previous)
