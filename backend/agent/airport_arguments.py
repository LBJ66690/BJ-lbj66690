"""Normalize flight search endpoints against the existing directory and provider index."""
import re

from backend.tools.model_probe import _airport_query

# Standard metro names absent from the project POI directory. The provider's
# installed airport/metro index resolves these names and confirms their codes.
CITY_NAMES = {"北京": "Beijing", "北京市": "Beijing", "上海": "Shanghai",
              "上海市": "Shanghai", "广州": "Guangzhou", "广州市": "Guangzhou"}


def normalize_airport(value, directory):
    if not isinstance(value, str):
        return value
    query = value.strip()
    if re.fullmatch(r"[A-Za-z]{3}", query):
        return query.upper()
    entities = directory.resolve(query)
    if len(entities) == 1:
        point = entities[0]
        if point.kind == "city" and query not in CITY_NAMES and point.airport_id:
            point = directory.get(point.airport_id)
        if point.kind == "airport" and re.fullmatch(r"[a-z]{3}", point.id):
            return point.id.upper()
    name = CITY_NAMES.get(query, query)
    try:
        from flights_mcp.airports import PlaceError, pick_place
    except ModuleNotFoundError as error:
        if error.name != "flights_mcp":
            raise
        return name
    try:
        return pick_place(_airport_query(name, None)).iata
    except PlaceError:
        return name
