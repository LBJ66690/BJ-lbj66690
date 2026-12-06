import unittest

from jsonschema import Draft202012Validator

from backend.tools.capabilities import CapabilityDirectory, DISCOVERY_SPEC
from backend.tools.registry import MCPRegistryError


def tool(service, name, alias, required=()):
    return {
        "service_id": service,
        "original_name": name,
        "alias": alias,
        "description": "Provider detail omitted from the compact catalog.",
        "input_schema": {
            "type": "object",
            "properties": {key: {"type": "string"} for key in required},
            "required": list(required),
        },
    }


class CapabilityDiscovery(unittest.TestCase):
    def test_catalog_describes_only_registered_valid_and_allowed_tools(self):
        route = tool("osm", "route", "osm_route", ("origin", "destination"))
        wrong_service = tool("other", "route", "other_route")
        invalid_schema = tool("local-web", "web_fetch", "web_fetch")
        invalid_schema["input_schema"]["type"] = "invalid"
        nearby = tool("osm", "find_nearby_pois", "nearby")
        directory = CapabilityDirectory([route, wrong_service, invalid_schema, nearby])

        catalog = directory.catalog({"map.route", "web.fetch", "missing"})
        self.assertEqual([row["id"] for row in catalog], ["map.route"])
        self.assertEqual(set(catalog[0]), {
            "id", "description", "read_only", "requires_confirmation", "required_fields",
        })
        self.assertEqual(catalog[0]["required_fields"], ["origin", "destination"])
        self.assertTrue(catalog[0]["read_only"])
        self.assertFalse(catalog[0]["requires_confirmation"])
        self.assertNotIn("Provider detail", catalog[0]["description"])

    def test_preferred_binding_then_alias_is_stable_for_any_registration_order(self):
        entries = [
            tool("flights", "get-tickets", "flight_rail"),
            tool("12306", "get-tickets", "zz_rail"),
            tool("12306", "get-tickets", "aa_rail"),
        ]
        for catalog in (entries, reversed(entries)):
            with self.subTest(catalog=catalog):
                self.assertEqual(CapabilityDirectory(catalog).discover(["rail.tickets"]),
                                 {"rail.tickets": "aa_rail"})

    def test_discover_refuses_unregistered_and_disallowed_ids(self):
        directory = CapabilityDirectory([tool("osm", "route", "osm_route")])
        self.assertEqual(directory.discover(), {"map.route": "osm_route"})
        self.assertEqual(directory.discover(allowed_ids=set()), {})
        self.assertEqual(directory.discover(["map.route"], allowed_ids={"map.route"}),
                         {"map.route": "osm_route"})
        for ids, allowed in [(["map.route"], set()), (["alias"], {"alias"})]:
            with self.subTest(ids=ids, allowed=allowed), self.assertRaises(MCPRegistryError) as caught:
                directory.discover(ids, allowed_ids=allowed)
            self.assertEqual(caught.exception.code, "capability_not_allowed")

    def test_discover_rejects_malformed_ids_in_schema_and_direct_calls(self):
        directory = CapabilityDirectory([tool("osm", "route", "osm_route")])
        schema = Draft202012Validator(DISCOVERY_SPEC["input_schema"])
        self.assertFalse(schema.is_valid({}))
        self.assertTrue(schema.is_valid({"capability_ids": ["map.route"]}))
        for ids in [None, [], ["map.route", "map.route"], ["a", "b", "c", "d", "e", "f"],
                    [None], [[]], [""], ["a" * 61], "map.route"]:
            with self.subTest(ids=ids):
                self.assertFalse(schema.is_valid({"capability_ids": ids}))
                with self.assertRaises(MCPRegistryError) as caught:
                    directory.discover(ids)
                self.assertEqual(caught.exception.code, "invalid_arguments")

    def test_supplier_form_capabilities_remain_read_only_and_require_confirmation(self):
        directory = CapabilityDirectory([
            tool("flights", "search_flights", "search_flights"),
            tool("12306", "get-tickets", "get-tickets"),
            tool("quote-catalog", "hotel_search", "hotel_search"),
        ])
        self.assertEqual(
            [(entry["id"], entry["read_only"], entry["requires_confirmation"])
             for entry in directory.catalog()],
            [("flight.search", True, True), ("hotel.search", True, True), ("rail.tickets", True, True)],
        )

    def test_existing_draft_saved_trip_and_map_search_can_be_discovered(self):
        entries = [
            tool("workbench", "propose_trip_draft", "propose_trip_draft"),
            tool("trip-history", "read_saved_trip", "read_saved_trip"),
            tool("amap-place", "search_map_places", "search_map_places"),
        ]
        directory = CapabilityDirectory(entries)
        self.assertEqual(directory.discover(["trip.draft", "trip.saved", "map.places"]), {
            "trip.draft": "propose_trip_draft",
            "trip.saved": "read_saved_trip",
            "map.places": "search_map_places",
        })
        drafts = directory.catalog({"trip.draft"})
        self.assertFalse(drafts[0]["read_only"])
        self.assertTrue(drafts[0]["requires_confirmation"])
        self.assertEqual(directory.goal_entries, {})

    def test_catalog_only_lists_inputs_supplied_by_the_model(self):
        directory = CapabilityDirectory([
            tool("parallel-search", "web_search", "search", ("search_queries", "session_id")),
        ])
        self.assertEqual(directory.catalog()[0]["required_fields"], ["search_queries"])
