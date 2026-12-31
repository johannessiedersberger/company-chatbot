"""MCP server: read-only access to the HubSpot CRM API.

Only search and read endpoints are called, so the chatbot cannot change CRM data.
"""

import os
from typing import Any, Literal

import httpx
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import PlainTextResponse

API_VERSION = "2026-03"
TOKEN = os.environ.get("HUBSPOT_ACCESS_TOKEN", "").strip()

ObjectType = Literal["contacts", "companies", "deals", "tickets"]
Operator = Literal["EQ", "NEQ", "LT", "LTE", "GT", "GTE", "CONTAINS_TOKEN", "HAS_PROPERTY", "NOT_HAS_PROPERTY"]

DEFAULT_PROPERTIES: dict[str, list[str]] = {
    "contacts": ["firstname", "lastname", "email", "phone", "company", "jobtitle", "lifecyclestage", "hubspot_owner_id"],
    "companies": ["name", "domain", "industry", "city", "country", "phone", "lifecyclestage", "hubspot_owner_id"],
    "deals": ["dealname", "amount", "deal_currency_code", "dealstage", "pipeline", "closedate", "hubspot_owner_id"],
    "tickets": ["subject", "content", "hs_pipeline_stage", "hs_ticket_priority", "createdate", "hubspot_owner_id"],
}

mcp = MCPServer(
    "hubspot-crm",
    instructions=(
        "Read-only access to the company's HubSpot CRM: contacts, companies, deals and tickets. "
        "Search first, then use get_crm_record for details and linked records. Stages and owners are "
        "internal IDs: resolve them with list_crm_properties, list_pipelines or list_owners before showing them."
    ),
)
http = httpx.AsyncClient(
    base_url="https://api.hubapi.com",
    headers={"Authorization": f"Bearer {TOKEN}"} if TOKEN else {},
    timeout=30,
)


async def call(method: str, path: str, **kwargs: Any) -> dict:
    if not TOKEN:
        return {"error": "HubSpot is not configured: HUBSPOT_ACCESS_TOKEN is empty."}
    try:
        response = await http.request(method, path, **kwargs)
    except httpx.HTTPError as error:
        return {"error": f"HubSpot is unreachable: {type(error).__name__}"}
    if response.is_success:
        return response.json()
    try:
        message = response.json().get("message", "")
    except ValueError:
        message = ""
    hints = {401: "The token is invalid.", 403: "The token lacks a scope.", 429: "Rate limit reached, retry shortly."}
    return {"error": f"HubSpot answered {response.status_code}. {hints.get(response.status_code, '')} {message}".strip()}


@mcp.tool()
async def search_crm(
    object_type: ObjectType,
    query: str = "",
    filter_property: str = "",
    filter_operator: Operator = "EQ",
    filter_value: str = "",
    sort_by: str = "",
    descending: bool = True,
    properties: list[str] | None = None,
    limit: int = 20,
    after: str = "",
) -> dict:
    """Search CRM records by free text and/or one property filter.

    Examples: query="Acme"; or filter_property="amount", filter_operator="GTE", filter_value="10000".
    Leave all search fields empty to list records. `properties` adds fields to the defaults.
    `total` in the result is the full number of matches; pass `paging.next.after` as `after` for more.
    """
    body: dict[str, Any] = {
        "limit": max(1, min(limit, 100)),
        "properties": DEFAULT_PROPERTIES[object_type] + (properties or []),
    }
    if query:
        body["query"] = query
    if filter_property:
        condition = {"propertyName": filter_property, "operator": filter_operator}
        if filter_operator not in ("HAS_PROPERTY", "NOT_HAS_PROPERTY"):
            condition["value"] = filter_value
        body["filterGroups"] = [{"filters": [condition]}]
    if sort_by:
        body["sorts"] = [{"propertyName": sort_by, "direction": "DESCENDING" if descending else "ASCENDING"}]
    if after:
        body["after"] = after
    return await call("POST", f"/crm/objects/{API_VERSION}/{object_type}/search", json=body)


@mcp.tool()
async def get_crm_record(object_type: ObjectType, record_id: int, properties: list[str] | None = None) -> dict:
    """Get one record by ID, including the IDs of linked contacts, companies, deals and tickets."""
    return await call(
        "GET",
        f"/crm/objects/{API_VERSION}/{object_type}/{record_id}",
        params={
            "properties": ",".join(DEFAULT_PROPERTIES[object_type] + (properties or [])),
            "associations": ",".join(kind for kind in DEFAULT_PROPERTIES if kind != object_type),
        },
    )


@mcp.tool()
async def list_crm_properties(object_type: ObjectType, name_contains: str = "") -> dict:
    """List the fields of an object type, with allowed values. Filter by name, there can be hundreds."""
    data = await call("GET", f"/crm/properties/{API_VERSION}/{object_type}")
    if "error" in data:
        return data
    needle = name_contains.casefold()
    matches = [p for p in data["results"] if needle in p["name"].casefold() or needle in p["label"].casefold()]
    return {
        "total": len(matches),
        "properties": [
            {
                "name": p["name"],
                "label": p["label"],
                "type": p["type"],
                "options": {o["value"]: o["label"] for o in p.get("options", [])[:50]},
            }
            for p in matches[:100]
        ],
    }


@mcp.tool()
async def list_pipelines(object_type: Literal["deals", "tickets"]) -> dict:
    """List pipelines and their stages, to translate stage IDs into names."""
    data = await call("GET", f"/crm/pipelines/{API_VERSION}/{object_type}")
    if "error" in data:
        return data
    return {
        "pipelines": [
            {"id": p["id"], "label": p["label"], "stages": {s["id"]: s["label"] for s in p["stages"]}}
            for p in data["results"]
        ]
    }


@mcp.tool()
async def list_owners(after: str = "") -> dict:
    """List HubSpot users who own records, to translate hubspot_owner_id into a name."""
    data = await call("GET", f"/crm/owners/{API_VERSION}", params={"limit": 200, **({"after": after} if after else {})})
    if "error" in data:
        return data
    owners = [
        {"id": o["id"], "name": f"{o.get('firstName') or ''} {o.get('lastName') or ''}".strip(), "email": o.get("email")}
        for o in data["results"]
    ]
    return {"owners": owners, "paging": data.get("paging")}


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


if __name__ == "__main__":
    mcp.run(
        "streamable-http",
        host="0.0.0.0",
        port=8000,
        stateless_http=True,
        transport_security=TransportSecuritySettings(allowed_hosts=["hubspot-mcp:8000"]),
    )
