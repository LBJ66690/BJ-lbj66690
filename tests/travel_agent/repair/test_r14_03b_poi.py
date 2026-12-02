from unittest import TestCase
from unittest.mock import patch

from backend import map_sdk, structured_tasks


class PlaceSearchTests(TestCase):
    def setUp(self):
        self.point = dict(point_id="amap:TEST1", provider_id="TEST1", label="协议测试",
                          address="", longitude=106.7, latitude=26.6, source="amap_poi",
                          coordinate_system="GCJ02")
        self.state = dict(origin=self.point, destination=None)

    def test_only_upstream_response_or_exact_saved_point_is_authoritative(self):
        with patch.object(map_sdk, "_poi_points", map_sdk.OrderedDict()):
            with self.assertRaises(ValueError):
                structured_tasks.validate_map_selection(self.state)
            map_sdk.remember_places({"pois": [dict(id="TEST1", name="协议测试", address=[], location="106.7,26.6")]})
            self.assertEqual(structured_tasks.validate_map_selection(self.state)["origin"], self.point)
        previous = dict(origin={**self.point, "confirmed_at":"2026-12-02"})
        self.assertEqual(structured_tasks.validate_map_selection(self.state,previous)["origin"],self.point)
        for field,value in (("longitude",107),("label","改名"),("coordinate_system","WGS84")):
            with self.subTest(field=field),self.assertRaises(ValueError):
                structured_tasks.validate_map_selection({**self.state,"origin":{**self.point,field:value}},previous)

    def test_bounded_city_keyword_pagination_and_rate(self):
        query = dict(city="贵阳", citylimit="true", page="1", offset="10", extensions="base", keywords="甲秀楼")
        with patch.object(map_sdk, "_poi_calls", map_sdk.deque()), patch.object(map_sdk.time,"monotonic",return_value=1):
            for field,value in (("city","北京"),("keywords","x"*65),("offset","100"),("page","2"),("url","unused")):
                self.assertFalse(map_sdk.admit_search({**query,field:value}))
            for _ in range(40):
                self.assertTrue(map_sdk.admit_search(query))
            self.assertFalse(map_sdk.admit_search(query))

    def test_search_path_closed_on_chat_proxy(self):
        self.assertEqual(map_sdk.forward(None,map_sdk.POI_PATH,{}, "http://127.0.0.1/").status_code,404)
