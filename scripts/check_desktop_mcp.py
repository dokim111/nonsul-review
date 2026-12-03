"""Exercise the exact local MCP server that Claude Desktop will launch from a packaged app."""

import json
import subprocess
import sys

requests = [
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "desktop-release-test", "version": "1"},
        },
    },
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
]
if __name__ == "__main__":
    command = sys.argv[1:]
    payload = "".join(json.dumps(req) + "\n" for req in requests).encode()
    output = subprocess.run(command, input=payload, stdout=subprocess.PIPE, timeout=60, check=True)
    init, catalog = (json.loads(line) for line in output.stdout.splitlines())
    assert init["result"]["serverInfo"]["name"] == "nonsul-grader"
    names = [tool["name"] for tool in catalog["result"]["tools"]]
    assert len(names) == len(set(names)) == 2
    print("Packaged Claude Desktop transport initialized successfully.")
