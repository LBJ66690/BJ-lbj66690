"""Versioned public travel directory. Names may resolve to several IDs."""
from dataclasses import dataclass, field
from pathlib import Path
from datetime import date
from urllib.parse import urlsplit
import json


@dataclass(frozen=True)
class Entity:
    id: str
    kind: str
    label: str
    aliases: tuple = ()
    parent_id: str | None = None
    authority_hosts: tuple = ()
    discovery_index: str | None = None
    links: tuple = ()
    directions: dict = field(default_factory=dict)
    coordinates: dict | None = None
    weather_area: str | None = None
    station_id: str | None = None
    airport_id: str | None = None
    region: str | None = None
    county: str | None = None
    core: bool = False
    source_url: str | None = None
    collected_at: str | None = None
    address: str | None = None


class Catalog:
    def __init__(self, rows, version='1.0'):
        self.version = version
        entities = [Entity(**{**row, "aliases":tuple(row.get("aliases", ())),
                              "links":tuple(row.get("links", ())),
                              "authority_hosts":tuple(row.get("authority_hosts", ()))}) for row in rows]
        self.entities = {item.id:item for item in entities}
        if len(self.entities) != len(entities):
            raise ValueError("目录 ID 重复")
        for item in entities:
            if item.kind not in {"poi","entrance","station","line_direction","airport","city","parking"} or not item.id or not item.label:
                raise ValueError("目录实体无效")
            if item.kind == "entrance" and (item.parent_id not in self.entities or self.entities[item.parent_id].kind != "poi"):
                raise ValueError("入口须关联实际景点 ID")
            if item.source_url:
                parsed = urlsplit(item.source_url)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                    raise ValueError("目录来源链接无效")
                date.fromisoformat(item.collected_at or "")
            if item.core and (item.kind != "poi" or item.parent_id or not item.region or not item.source_url):
                raise ValueError("核心景点须是独立且有来源的景点")
            if item.coordinates is not None:
                coords=item.coordinates
                if (coords["system"] != "WGS84" or not -90 <= coords["latitude"] <= 90
                        or not -180 <= coords["longitude"] <= 180 or not coords["source_url"].startswith("https://")):
                    raise ValueError("目录坐标无效")
            for ref, kind in ((item.station_id,"station"),(item.airport_id,"airport")):
                allowed = {"city", "poi", "entrance"} if kind == "station" else {"city"}
                valid_reference = (item.kind in allowed and ref in self.entities
                                   and self.entities[ref].kind == kind)
                if ref is not None and not valid_reference:
                    raise ValueError("城市交通端点须关联已登记的车站或机场")
            authority_links = (*item.links, {"url": item.discovery_index}) if item.discovery_index else item.links
            for link in authority_links:
                parsed = urlsplit(link["url"])
                if parsed.scheme != "https" or parsed.hostname not in item.authority_hosts or parsed.username or parsed.password:
                    raise ValueError("官方链接与已登记权威域不匹配")

    def get(self, entity_id):
        return self.entities.get(entity_id)

    def taxi_matches(self, text):
        """Resolve an endpoint, leaving equal names or aliases for the traveler to disambiguate."""
        if not isinstance(text, str) or not text.strip():
            return []
        name = text.strip()
        matches = [item for item in self.resolve(name)
                   if item.kind in {"poi", "entrance", "station", "airport", "parking"}]
        official = [item for item in matches if name.casefold() == item.label.casefold()]
        return official or matches

    def taxi_city(self, item):
        parent = self.get(item.parent_id)
        region = item.region or (parent.region if parent else None)
        if not region:
            return None
        return {"黔南": "黔南布依族苗族自治州", "黔东南": "黔东南苗族侗族自治州"}.get(
            region, region if region.endswith(("市", "州")) else region + "市")

    def resolve(self, text, *, kind=None, region=None):
        key = text.strip().casefold()
        if region:
            region = region.strip()
        candidates = [item for item in self.entities.values()
                      if (kind is None or item.kind == kind)
                      and (region is None or region in (item.region, f"{item.region}市", f"{item.region}州"))]
        exact = self.get(text)
        if exact in candidates:
            return [exact]
        matches = [item for item in candidates if key in {name.casefold() for name in (item.label, *item.aliases)}]
        if matches:
            return matches
        # Visitors can name an access point together with its documented parent.
        compact = "".join(key.split())
        return [item for item in candidates if (parent := self.get(item.parent_id))
                and compact == "".join((parent.label + item.label).casefold().split())]


def public_catalog():
    data = Path(__file__).resolve().parent / "data"
    base = json.loads((data / "travel_catalog_v1.json").read_bytes())
    patch = json.loads((data / "travel_catalog_m18.json").read_bytes())
    rows = {row["id"]: row for row in base["entities"]}
    if len(rows) != len(base["entities"]) or len({r["id"] for r in patch["entities"]}) != len(patch["entities"]):
        raise ValueError("目录 ID 重复")
    for update in patch["entities"]:
        prior = rows.get(update["id"], {})
        aliases = list(dict.fromkeys([*prior.get("aliases", ()), *update.get("aliases", ())]))
        rows[update["id"]] = {**prior, **update, "aliases": aliases}
    return Catalog(rows.values(), patch["version"])
