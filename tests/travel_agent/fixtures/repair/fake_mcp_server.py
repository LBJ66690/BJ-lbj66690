"""Fixture-only JSON-RPC/stdio service. Business data is synthetic."""
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

FIXTURE = True
SCHEMA = {"type":"object","properties":{"mode":{"enum":["ok","disconnect","hang"]}}}


def main():
    census = Path(sys.argv[1])
    tag = sys.argv[2] if len(sys.argv)>2 else "v1"
    session = uuid4().hex
    for line in sys.stdin:
        item = json.loads(line)
        if "id" not in item:
            continue
        method = item["method"]
        if method == "initialize":
            kind = "initialize"
            result = {"protocolVersion":item["params"]["protocolVersion"],
                      "capabilities":{"tools":{}}, "serverInfo":{"name":"repair-fixture","version":"1"}}
        elif method == "tools/list":
            kind = "list"
            result = {"tools":[{"name":"fixture_lookup","inputSchema":SCHEMA}]}
        elif method == "tools/call":
            kind = "call"
            mode = item["params"].get("arguments",{}).get("mode","ok")
            if mode == "disconnect":
                os._exit(0)
            if mode == "hang":
                time.sleep(10)
            result = {"structuredContent":{"fixture":True,"session":session,"tag":tag},"content":[]}
        else:
            raise AssertionError(method)
        with census.open("a", encoding="utf-8") as output:
            output.write(json.dumps({"kind":kind,"session":session,"pid":os.getpid()})+"\n")
        print(json.dumps({"jsonrpc":"2.0","id":item["id"],"result":result}),flush=True)


if __name__ == "__main__":
    main()
