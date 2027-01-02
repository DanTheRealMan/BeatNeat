"""The argument check for the two ways in that don't pass ``AutomationService.invoke``.

A dedicated HTTP route and a typed MCP tool call the service themselves. FastAPI leaves out a query
parameter that it doesn't know, and the MCP SDK an argument, without a word. Both also read "yes"
and 1 as true. So each request is checked here first, by the rules of
:mod:`beatneat.automation.argument_rules`."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterator
from typing import TYPE_CHECKING, Any, Final

from beatneat.automation.argument_rules import (
    ARGUMENT_STATUS,
    OWN_CHECK,
    WRONG_KIND,
    ArgumentRefused,
    argument_document,
    call_value,
    check_arguments,
    check_names,
)
from beatneat.automation.interface_map import route_operation, tool_operation

if TYPE_CHECKING:
    from fastapi import Request
    from mcp.server import MCPServer

GENERIC_ROUTE: Final = "/v1/operations/{operation}"
GENERIC_TOOL: Final = "operation_call"


def request_checker() -> Callable[[Request, str], Awaitable[None]]:
    """The check of one HTTP app: ``await check(request, route)`` before the route's own work."""

    from fastapi import HTTPException
    from fastapi.exceptions import RequestValidationError

    operations = frozenset(argument_document()["operations"])
    queries: dict[tuple[str, str], frozenset[str]] = {}

    def query_names(request: Request, method: str, route: str) -> frozenset[str]:
        known = queries.get((method, route))
        if known is None:
            names = _query_names(getattr(request.scope.get("route"), "dependant", None))
            known = queries[method, route] = frozenset(names)
        return known

    async def check(request: Request, route: str) -> None:
        method = request.method.upper()
        if route == GENERIC_ROUTE:
            operation = str(request.path_params.get("operation", ""))
        else:
            operation = route_operation(method, route, operations) or ""
        subject = operation or f"{method} {route}"
        place: tuple[str, ...] = ("query",)
        try:
            unknown = request.query_params.keys() - query_names(request, method, route)
            if unknown and operation in OWN_CHECK:
                raise RequestValidationError([])  # The answer never repeats what was sent.
            check_names(subject, sorted(unknown), query_names(request, method, route))
            place = ("body",)
            document = await _json_object(request) if operation else None
            if document is None or operation in OWN_CHECK:
                return
            if route == GENERIC_ROUTE:
                check_names(subject, document, ("arguments",))
                place = ("body", "arguments")
                document = document.get("arguments")
            check_arguments(operation, document)
        except ArgumentRefused as refused:
            first = refused.problems[0]
            if (
                first.code == WRONG_KIND
                and first.where
                and (len(first.where) == 1 or isinstance(first.where[1], int))
                and call_value(operation, first.where[0])
            ):
                raise HTTPException(status_code=400, detail=first.message) from refused
            raise HTTPException(
                status_code=ARGUMENT_STATUS, detail=refused.http_detail(inside=place)
            ) from refused

    return check


def _query_names(dependant: Any) -> Iterator[str]:
    """The query parameters of a route and of what it depends on."""

    if dependant is not None:
        yield from (field.alias for field in dependant.query_params)
        for other in dependant.dependencies:
            yield from _query_names(other)


async def _json_object(request: Request) -> dict[str, Any] | None:
    """The body, already read once by FastAPI. None: no JSON object, which the route refuses."""

    try:
        document = await request.json() if await request.body() else None
    except (UnicodeDecodeError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def check_tool_arguments(server: MCPServer) -> None:
    """Refuse what a tool doesn't know, before the call is counted as work."""

    from mcp.server.mcpserver.exceptions import ToolError

    manager: Any = server._tool_manager
    operations = frozenset(argument_document()["operations"])
    original = manager.call_tool

    def check(name: str, arguments: dict[str, Any]) -> None:
        tool = manager.get_tool(name)
        operation = tool_operation(name, operations)
        if tool is None or operation in OWN_CHECK:
            return
        # Some clients send a list or an object as JSON in a text. The SDK reads it, so here too.
        values = tool.fn_metadata.pre_parse_json(arguments)
        if operation is not None:
            check_arguments(operation, values)
            return
        check_names(name, values, tool.parameters.get("properties", {}))
        if name == GENERIC_TOOL:
            check_arguments(str(values.get("operation", "")), values.get("arguments"))

    async def checked(name: str, arguments: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        try:
            check(name, arguments)
        except ArgumentRefused as refused:
            detail = {"status": ARGUMENT_STATUS, **refused.document()}
            raise ToolError(f"Error executing tool {name}: {json.dumps(detail)}") from refused
        return await original(name, arguments, *args, **kwargs)

    manager.call_tool = checked


def say_what_tools_know(server: MCPServer) -> None:
    """Say in the schema that a client reads that a tool takes no other arguments."""

    manager: Any = server._tool_manager
    for tool in manager.list_tools():
        tool.parameters["additionalProperties"] = False
