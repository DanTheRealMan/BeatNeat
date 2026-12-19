"""The Genres over time routes (``POST /v1/analytics/genres/...``) and MCP tools.

Each route checks its body with a strict model (unknown fields refused), then runs the same
operation as the generic call (``analytics.genres.*``); a refusal is a 400. Each MCP tool is
read-only and idempotent.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat

from beatneat.automation.genre_history_catalog import PLAYED_BY_YEAR_MOVED
from beatneat.domain.mood_map import MoodAcross, MoodAxis

# 0.8.64: ``played`` (Played in): the year each play was played.
Basis = Literal["original", "release", "added", "played"]
Matching = Literal["variants", "exact"]
Grouping = Literal["family", "genre", "style", "mood", "tempo", "key"]
Fact = Literal["mood", "tempo", "key"]
Level = Literal["family", "genre"]
Name = Annotated[str, Field(min_length=1, max_length=1_024)]
# A whole year, as the generic operation takes it: a JSON integer, never a string ("1980") or a
# number with a fraction part, even a zero one (1980.0). Strict, so neither route nor tool
# turns one into the other before the operation's own check.
Year = Annotated[int, Field(strict=True, ge=1800, le=2100)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filters: dict[str, Any] | None = None


class _Years(_Body):
    # 0.8.64: the Genre explorer's year range, by ``basis`` (both years or neither).
    basis: Basis | None = None
    year_by: Basis | None = None
    year_from: Year | None = None
    year_to: Year | None = None


class GenreSeriesRequest(_Years):
    level: Level | None = None
    grain: Literal["year", "decade"] | None = None
    measure: Literal["tracks", "albums", "artists", "plays"] | None = None
    family: Name | None = None
    top: int | None = Field(default=None, ge=1, le=100)
    plays_source: Literal["plex", "jriver", "kodi"] | None = None
    account: Annotated[str, Field(max_length=200)] | None = None


class GenreOverviewRequest(_Years):
    pass


class GenreFlowsRequest(_Years):
    unit: Literal["artists", "album_artists"] | None = None
    sample: int | None = Field(default=None, ge=0, le=100)


class GenreFlowMembersRequest(_Body):
    mark: dict[str, Any]


class GenreGraphRequest(_Years):
    scope: Literal["track", "album"] | None = None
    max_nodes: int | None = Field(default=None, ge=1, le=500)
    max_edges: int | None = Field(default=None, ge=0, le=2_000)
    min_tracks: int | None = Field(default=None, ge=1, le=1_000_000)
    min_together: int | None = Field(default=None, ge=1, le=1_000_000)
    min_lift: float | None = Field(default=None, ge=0, le=1_000_000)
    family: Name | None = None
    relations: bool | None = None


class GenreTaxonomyRequest(_Years):
    genres_per_family: int | None = Field(default=None, ge=0, le=200)
    artists_per_genre: int | None = Field(default=None, ge=0, le=50)


class GenreArtistsRequest(_Years):
    text: Annotated[str, Field(max_length=1_024)] | None = None
    limit: int | None = Field(default=None, ge=1, le=200)
    matching: Matching | None = None
    albums_and_songs: StrictBool | None = None


class GenreEvolutionRequest(_Years):
    artists: list[Name] = Field(min_length=1, max_length=8)
    grouping: Grouping | None = None
    matching: Matching | None = None
    compare: list[Name] | None = Field(default=None, min_length=1, max_length=8)


class GenreOwnedPlayedRequest(_Years):
    level: Level | None = None
    family: Name | None = None
    account: Annotated[str, Field(max_length=200)] | None = None
    period: Literal["all_time", "last_12_months"] | None = None


class GenreGridRequest(_Years):
    rows_by: Fact | None = None
    columns_by: Fact | None = None
    family: Name | None = None
    mood_axis: MoodAxis | None = None
    mood_across: MoodAcross | None = None
    mood_box: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat] | None = None
    style: Name | None = None


class GenreFingerprintPin(BaseModel):
    """One artist, album (its key) or song (its track id)."""

    model_config = ConfigDict(extra="forbid")

    artist: Name | None = None
    album: Name | None = None
    song: int | None = Field(default=None, ge=1)


class GenreFingerprintsRequest(_Years):
    artists: int | None = Field(default=None, ge=1, le=100)
    genres: int | None = Field(default=None, ge=1, le=50)
    matching: Matching | None = None
    similar_to: Name | None = None
    sort: Literal["tracks", "similarity"] | None = None
    pins: list[GenreFingerprintPin] | None = Field(default=None, max_length=24)


class GenreLifecyclesRequest(_Years):
    level: Level | None = None
    family: Name | None = None
    top: int | None = Field(default=None, ge=1, le=60)


class GenreSelectRequest(_Body):
    marks: list[dict[str, Any]] = Field(min_length=1, max_length=256)
    level: Literal["tracks", "albums", "artists"] | None = None
    label: Annotated[str, Field(max_length=1_024)] | None = None
    limit: int | None = Field(default=None, ge=0, le=500)
    offset: int | None = Field(default=None, ge=0, le=10_000_000)


REQUESTS: dict[str, type[_Body]] = {
    "analytics.genres.series": GenreSeriesRequest,
    "analytics.genres.overview": GenreOverviewRequest,
    "analytics.genres.flows": GenreFlowsRequest,
    "analytics.genres.flow_members": GenreFlowMembersRequest,
    "analytics.genres.graph": GenreGraphRequest,
    "analytics.genres.taxonomy": GenreTaxonomyRequest,
    "analytics.genres.artists": GenreArtistsRequest,
    "analytics.genres.evolution": GenreEvolutionRequest,
    "analytics.genres.owned_played": GenreOwnedPlayedRequest,
    "analytics.genres.grid": GenreGridRequest,
    "analytics.genres.fingerprints": GenreFingerprintsRequest,
    "analytics.genres.lifecycles": GenreLifecyclesRequest,
    "analytics.genres.select": GenreSelectRequest,
}


def route_path(operation: str) -> str:
    return "/v1/" + operation.replace(".", "/").replace("_", "-")


def add_genre_history_routes(
    app: FastAPI,
    service: Any,
    *,
    dependencies: list[Any],
    refusals_as_400: Callable[[Callable[[], Any]], Any],
) -> None:
    """One ``POST`` route per ``analytics.genres.*`` operation (see the module)."""

    def route(operation: str, model: type[_Body]) -> Callable[..., dict[str, Any]]:
        def handler(request: Any) -> dict[str, Any]:
            arguments = request.model_dump(mode="json", exclude_none=True)
            result: dict[str, Any] = refusals_as_400(lambda: service.invoke(operation, arguments))
            return result

        handler.__annotations__ = {"request": model, "return": dict[str, Any]}
        handler.__name__ = operation.replace(".", "_")
        handler.__doc__ = "Read-only: " + operation + " (Genres over time)."
        return handler

    for operation, model in REQUESTS.items():
        app.post(route_path(operation), tags=["library"], dependencies=dependencies)(
            route(operation, model)
        )

    @app.post(
        "/v1/analytics/genres/played-by-year",
        dependencies=dependencies,
        deprecated=True,
        include_in_schema=False,
    )
    def retired_played_by_year() -> None:
        raise HTTPException(status_code=410, detail=PLAYED_BY_YEAR_MOVED)


def _plain(value: Any) -> Any:
    """An argument as the operations take it: a tool gets its own models back."""

    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", exclude_none=True)
    return [_plain(item) for item in value] if isinstance(value, list) else value


def add_genre_history_tools(server: Any, service: Any, present: Callable[..., Any]) -> None:
    """One read-only MCP tool per ``analytics.genres.*`` operation, named after it."""

    from mcp.types import ToolAnnotations

    from beatneat.automation.genre_history_catalog import GENRE_HISTORY_SUMMARIES

    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True)

    def tool(operation: str) -> Callable[..., dict[str, Any]]:
        def call(**arguments: Any) -> dict[str, Any]:
            plain = {name: _plain(value) for name, value in arguments.items()}
            result: dict[str, Any] = service.invoke(operation, present(**plain))
            return result

        return call

    for operation, model in REQUESTS.items():
        call = tool(operation)
        call.__name__ = operation.replace(".", "_")
        call.__doc__ = GENRE_HISTORY_SUMMARIES[operation]
        _typed(call, model)
        server.tool(annotations=annotations)(call)


def _typed(call: Callable[..., Any], model: type[BaseModel]) -> None:
    """Give a tool the request model's fields as keyword parameters (its schema)."""

    import inspect

    parameters = [
        inspect.Parameter(
            name,
            inspect.Parameter.KEYWORD_ONLY,
            default=None if not field.is_required() else inspect.Parameter.empty,
            annotation=field.annotation,
        )
        for name, field in model.model_fields.items()
    ]
    call.__signature__ = inspect.Signature(parameters)  # type: ignore[attr-defined]
    call.__annotations__ = {parameter.name: parameter.annotation for parameter in parameters} | {
        "return": dict[str, Any]
    }


__all__ = ["REQUESTS", "add_genre_history_routes", "add_genre_history_tools", "route_path"]
