"""Every REST operation of the app, reachable from MCP.

The named tools cover the common jobs. This reaches the rest, and whatever is
added later, by dispatching to the same routes the app's own window uses, so
they check the control lock and validate input the same way.

Live streams over WebSockets are not requests, so they are not reachable here.
"""
from __future__ import annotations

import json
import re

import anyio
import anyio.from_thread
import httpx

from ..config import DATA_DIR
from ..security import ACCESS_TOKEN

# These answer with the pairing link, which carries the access token: it must
# not end up in a model's context.
BLOCKED = ("/api/qr", "/connect")
# The window's own channel for app_ui: answering it here would fake a click.
UI_PREFIX = "/api/ui/"
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
MAX_TEXT = 200_000
DOWNLOADS = DATA_DIR / "mcp_downloads"


def _app():
    from ..main import app    # imported late: app.main imports the MCP server
    return app


def _resolve(node, schemas: dict, depth: int = 0):
    """An OpenAPI schema fragment with its ``$ref`` links filled in."""
    if isinstance(node, list):
        return [_resolve(item, schemas, depth) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        name = node["$ref"].rsplit("/", 1)[-1]
        if depth >= 4:
            return {"type": name}
        return _resolve(schemas[name], schemas, depth + 1)
    return {key: _resolve(value, schemas, depth)
            for key, value in node.items() if key != "title"}


def operations() -> list[dict]:
    """All documented routes that may be called."""
    spec = _app().openapi()
    schemas = spec.get("components", {}).get("schemas", {})
    found = []
    for path, item in spec["paths"].items():
        if (not path.startswith("/api/") or path in BLOCKED
                or path.startswith(UI_PREFIX)):
            continue
        for method, op in item.items():
            entry = {"method": method.upper(), "path": path,
                     "summary": op.get("summary", "")}
            if op.get("description"):
                entry["description"] = op["description"]
            params = [{"name": p["name"], "in": p["in"],
                       "required": p.get("required", False),
                       "schema": _resolve(p.get("schema", {}), schemas)}
                      for p in op.get("parameters", []) if p["in"] != "header"]
            if params:
                entry["parameters"] = params
            content = op.get("requestBody", {}).get("content", {})
            if "application/json" in content:
                entry["body"] = _resolve(
                    content["application/json"]["schema"], schemas)
            found.append(entry)
    return found


def describe(search: str = "") -> dict:
    """The routes as one line each, or in full for those matching *search*."""
    found = operations()
    if not search:
        return {"operations": [
            f"{op['method']} {op['path']} - {op['summary']}" for op in found],
            "hint": "pass search=<part of a path> for parameters and body"}
    words = search.lower()
    return {"operations": [
        op for op in found
        if words in f"{op['method']} {op['path']} {op['summary']}".lower()]}


def check_path(path: str) -> str:
    """*path* as the server will route it, or an error."""
    if not path.startswith("/api/") or "?" in path or "#" in path:
        raise ValueError("path must start with /api/ and carry no query; "
                         "pass query separately")
    routed = httpx.URL("http://127.0.0.1" + path).path
    if (not routed.startswith("/api/") or ".." in routed
            or routed.rstrip("/").lower() in BLOCKED
            or routed.lower().startswith(UI_PREFIX)):
        raise ValueError(f"{path} is not available over MCP")
    return path


async def _send(method: str, path: str, query, body, client_id: str):
    transport = httpx.ASGITransport(app=_app())
    async with httpx.AsyncClient(transport=transport,
                                 base_url="http://127.0.0.1") as client:
        return await client.request(
            method, path, params=query, json=body,
            headers={"Authorization": f"Bearer {ACCESS_TOKEN}",
                     "X-Client-Id": client_id})


def _run(*args):
    """Run the request on the server's own loop when called from a tool."""
    try:
        anyio.from_thread.run_sync(lambda: None)
    except RuntimeError:        # not a worker thread: there is no server loop
        return anyio.run(_send, *args)
    return anyio.from_thread.run(_send, *args)


def _save(response: httpx.Response, path: str) -> dict:
    named = re.search(r'filename="?([^";]+)',
                      response.headers.get("content-disposition", ""))
    name = re.sub(r"[^A-Za-z0-9._-]", "_",
                  named.group(1) if named else path.strip("/"))
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    target = DOWNLOADS / name
    target.write_bytes(response.content)
    return {"file": str(target), "bytes": len(response.content)}


def request(method: str, path: str, query: dict | None, body,
            client_id: str) -> dict:
    method = method.upper()
    if method not in METHODS:
        raise ValueError(f"method must be one of {', '.join(METHODS)}")
    response = _run(method, check_path(path), query, body, client_id)
    kind = response.headers.get("content-type", "").split(";")[0]
    if response.status_code >= 400:
        raise ValueError(f"HTTP {response.status_code}: {response.text[:2000]}")
    result: dict = {"status": response.status_code}
    if kind == "application/json":
        if len(response.text) <= MAX_TEXT:
            result["json"] = json.loads(response.text)
        else:
            result.update(_save(response, path + ".json"))
    elif kind.startswith("text/") and len(response.text) <= MAX_TEXT:
        result["text"] = response.text
    else:
        result.update(_save(response, path))
    return result
