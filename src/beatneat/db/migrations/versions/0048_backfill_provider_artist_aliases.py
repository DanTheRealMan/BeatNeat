"""Backfill provider artist aliases from retained historical evidence.

Revision ID: 0048_backfill_provider_artist_aliases
Revises: 0047_provider_artist_alias_graph
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping, Sequence

import sqlalchemy as sa
from alembic import op

revision = "0048_backfill_provider_artist_aliases"
down_revision = "0047_provider_artist_alias_graph"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Populate the alias graph from already-retained MusicBrainz result payloads."""

    bind = op.get_bind()
    results = sa.table(
        "provider_results",
        sa.column("provider", sa.String(length=64)),
        sa.column("payload", sa.Text()),
        sa.column("retrieved_at", sa.DateTime(timezone=True)),
    )
    aliases = sa.table(
        "provider_artist_aliases",
        sa.column("provider", sa.String(length=64)),
        sa.column("provider_artist_id", sa.String(length=128)),
        sa.column("normalized_alias", sa.String(length=500)),
        sa.column("alias", sa.Text()),
        sa.column("retrieved_at", sa.DateTime(timezone=True)),
    )
    existing = {
        (str(row.provider), str(row.provider_artist_id), str(row.normalized_alias))
        for row in bind.execute(
            sa.select(
                aliases.c.provider,
                aliases.c.provider_artist_id,
                aliases.c.normalized_alias,
            )
        )
    }
    pending: dict[tuple[str, str, str], dict[str, object]] = {}
    rows = bind.execute(
        sa.select(results.c.payload, results.c.retrieved_at).where(
            results.c.provider == "musicbrainz"
        )
    )
    for row in rows:
        payload = _payload(row.payload)
        identities = payload.get("artist_identities")
        if not isinstance(identities, list) or len(identities) > 32:
            continue
        for identity in identities:
            if not isinstance(identity, Mapping):
                continue
            raw_id = identity.get("artist_id")
            if not isinstance(raw_id, str) or not raw_id.strip() or len(raw_id) > 128:
                continue
            names: list[str] = []
            for name_key in ("credited_name", "canonical_name", "sort_name"):
                value = identity.get(name_key)
                if isinstance(value, str) and value.strip():
                    names.append(value)
            raw_aliases = identity.get("aliases")
            if isinstance(raw_aliases, list) and len(raw_aliases) <= 256:
                names.extend(value for value in raw_aliases if isinstance(value, str))
            for value in names:
                clean = " ".join(value.split())
                normalized = _alias_key(clean)
                key = ("musicbrainz", raw_id.strip(), normalized)
                if not clean or len(clean) > 500 or not normalized or key in existing:
                    continue
                candidate = {
                    "provider": "musicbrainz",
                    "provider_artist_id": raw_id.strip(),
                    "normalized_alias": normalized,
                    "alias": clean,
                    "retrieved_at": row.retrieved_at,
                }
                current = pending.get(key)
                if current is None or row.retrieved_at >= current["retrieved_at"]:
                    pending[key] = candidate
    if pending:
        bind.execute(aliases.insert(), list(pending.values()))


def downgrade() -> None:
    """Retain derived aliases because their rows are valid under revision 0047."""


def _payload(value: object) -> Mapping[str, object]:
    if not isinstance(value, str):
        return {}
    try:
        payload = json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, Mapping) else {}


def _alias_key(value: str) -> str:
    normalized = (
        unicodedata.normalize("NFKC", value).casefold().replace("&", " and ").replace("+", " and ")
    )
    return "".join(character for character in normalized if character.isalnum())
