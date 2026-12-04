"""Read the saved version visible to the authenticated chat session."""
from backend.tools.registry import MCPRegistryError
from travel_state_app import AuthRequired, NotFound

NAME = "read_saved_trip"
DESCRIPTION = ("只读当前登录账户已保存行程的地点编号。省略 trip_id 时读取最近保存的版本；"
               "需要登记名称时，用返回的 poi_ids 逐项查询地点目录。")
TOOL = {"alias":NAME,"original_name":NAME,"service_id":"trip-history","description":DESCRIPTION,
        "input_schema":{"type":"object","properties":{"trip_id":{"type":"string","minLength":1,"maxLength":128}},
                        "additionalProperties":False}}


def read_saved_trip(application, token, arguments):
    if not isinstance(arguments,dict) or arguments.keys()-{"trip_id"}:
        raise MCPRegistryError("invalid_arguments")
    trip_id = arguments.get("trip_id")
    if "trip_id" in arguments and (not isinstance(trip_id,str) or not 1<=len(trip_id)<=128):
        raise MCPRegistryError("invalid_arguments")
    repo = application.repository
    try:
        with repo.connection() as db:
            db.execute("BEGIN")
            owner = application._owner(db,token)
            if trip_id is None:
                row = db.execute("""SELECT v.trip_id FROM trip_versions v JOIN trips t USING (trip_id)
                                    WHERE t.owner_id=? ORDER BY v.rowid DESC LIMIT 1""",(owner,)).fetchone()
                if row is None:
                    return {"status":"not_found","poi_ids":[]}
                trip_id = row["trip_id"]
            version = repo.version(db,owner,trip_id)
    except AuthRequired:
        raise MCPRegistryError("authorization") from None
    except NotFound:
        return {"status":"not_found","poi_ids":[]}
    days = ((version.timeline or {}).get("result") or {}).get("days") or []
    ids = list(dict.fromkeys(stop["poi_id"] for day in days for stop in day.get("stops",[])
                             if isinstance(stop.get("poi_id"),str) and stop["poi_id"]))
    return {"status":"found" if ids else "no_place_ids","trip_id":version.trip_id,
            "revision":version.revision,"poi_ids":ids}
