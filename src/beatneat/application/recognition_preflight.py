"""Prepare a single exact, cost-bound excerpt for local audition."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Final

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from beatneat.application.metadata_mutation import MetadataMutationError, capture_file_identity
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.paid_budget import COMBINED_REFUSAL, PAID_REQUEST, exceeds_ceiling
from beatneat.audio.media import is_supported_media_path
from beatneat.audio.recognition_excerpt import (
    AUDD_MAX_EXCERPT_MS,
    RecognitionExcerpt,
    pcm_wav_excerpt,
)
from beatneat.db.ai_evidence_repository import month_of, utc_now
from beatneat.db.engine import SessionFactory
from beatneat.db.recognition_repository import (
    RecognitionEvidence,
    RecognitionRepository,
    RecognitionTrack,
)
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.providers.audd_prepaid import AudDPrepaidReply

_MAX_SOURCE_BYTES: Final = 64 * 1024 * 1024
_SOURCE_LIMIT_MESSAGE: Final = "Tracks over 64 MiB cannot be auditioned for paid recognition."
AUDD_TERMS_VERSION: Final = "audd-2026-11-27"
AUDD_PUBLISHED_QUOTE_DATE: Final = "2026-11-27"
AUDD_PUBLISHED_QUOTE_SOURCE: Final = "https://dashboard-api.audd.io/agent/"
AUDD_PUBLISHED_QUOTE_MICROUNITS: Final = 5_000
_MAX_COST_MICROUNITS: Final = 1_000_000_000_000
type ExcerptDecoder = Callable[[bytes, str, int, int], RecognitionExcerpt]


class RecognitionRefused(ValueError):
    """The current excerpt does not have valid recognition authority."""


@dataclass(frozen=True, slots=True)
class RecognitionCharge:
    currency: str
    amount: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            raise RecognitionRefused("Supply a three-letter currency code.")
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount < 0:
            raise RecognitionRefused("Supply a finite, nonnegative charge.")


@dataclass(frozen=True, slots=True)
class RecognitionPreview:
    source: PathIdentity
    excerpt: RecognitionExcerpt
    quote: RecognitionCharge
    cost_cap: RecognitionCharge


@dataclass(frozen=True, slots=True, eq=False)
class _RecognitionApproval:
    preview: RecognitionPreview


@dataclass(frozen=True, slots=True)
class RecognitionMatch:
    title: str
    artist: str


@dataclass(frozen=True, slots=True)
class SimulatedRecognitionEvidence:
    source: PathIdentity
    clip_sha256: str
    quoted_charge: RecognitionCharge
    match: RecognitionMatch | None


class RecognitionPreflight:
    """Bind one local track, the auditioned bytes, the cap and one simulated attempt.

    Preparation and approval consumption read the source and belong on a worker when invoked
    from a desktop workflow. The attempt reservation lives in this session.
    """

    def __init__(
        self,
        source: Path,
        *,
        cost_cap: RecognitionCharge,
        max_excerpt_ms: int,
        decoder: ExcerptDecoder | None = None,
    ) -> None:
        if type(max_excerpt_ms) is not int or max_excerpt_ms <= 0:
            raise RecognitionRefused("Supply a positive excerpt limit.")
        if not isinstance(cost_cap, RecognitionCharge):
            raise RecognitionRefused("Supply a per-track cost cap.")
        self._source = source.absolute()
        self._cost_cap = cost_cap
        self._max_excerpt_ms = max_excerpt_ms
        self._decoder = decoder
        self._lock = Lock()
        self._preview: RecognitionPreview | None = None
        self._approval: _RecognitionApproval | None = None
        self._attempted = False

    def prepare(
        self,
        *,
        start_ms: int,
        length_ms: int,
        quote: RecognitionCharge,
        check_source: Callable[[PathIdentity], None] | None = None,
    ) -> RecognitionPreview:
        """Read an immutable source snapshot and make the exact audition offer."""

        with self._lock:
            if self._attempted:
                raise RecognitionRefused("This track has used its recognition attempt.")
            self._preview = None
            self._approval = None
            if (
                not isinstance(quote, RecognitionCharge)
                or quote.currency != self._cost_cap.currency
                or quote.amount > self._cost_cap.amount
            ):
                raise RecognitionRefused(
                    "The quoted charge must fit this track's cap and currency."
                )
            if type(length_ms) is not int or not 0 < length_ms <= self._max_excerpt_ms:
                raise RecognitionRefused("Choose a duration within the excerpt limit.")
            suffix = self._source.suffix.lower()
            if self._decoder is None and suffix != ".wav":
                raise RecognitionRefused("This local audition accepts a PCM WAV source.")
            if self._decoder is not None and not is_supported_media_path(self._source):
                raise RecognitionRefused("Choose a supported audio file for recognition.")
            try:
                if self._source.lstat().st_size > _MAX_SOURCE_BYTES:
                    raise RecognitionRefused(_SOURCE_LIMIT_MESSAGE)
                identity = capture_file_identity(self._source)
                if identity.size_bytes > _MAX_SOURCE_BYTES:
                    raise RecognitionRefused(_SOURCE_LIMIT_MESSAGE)
                if check_source is not None:
                    check_source(identity)
                with identity.path.open("rb") as stream:
                    data = stream.read(identity.size_bytes + 1)
                if (
                    len(data) != identity.size_bytes
                    or sha256(data).hexdigest() != identity.sha256_hex
                ):
                    raise RecognitionRefused("The source changed during excerpt preparation.")
                excerpt = (
                    pcm_wav_excerpt(data, start_ms=start_ms, length_ms=length_ms)
                    if self._decoder is None
                    else self._decoder(data, suffix, start_ms, length_ms)
                )
            except RecognitionRefused:
                raise
            except (OSError, MetadataMutationError, ValueError):
                raise RecognitionRefused(
                    "The source could not supply a complete excerpt."
                ) from None
            preview = RecognitionPreview(identity, excerpt, quote, self._cost_cap)
            self._preview = preview
            return preview

    def approve(self, preview: RecognitionPreview, *, confirmed: bool) -> _RecognitionApproval:
        """Bind an explicit affirmative decision to the current offer."""

        with self._lock:
            if self._preview is not preview or self._attempted:
                raise RecognitionRefused("Prepare the current excerpt before approving it.")
            self._approval = None
            if confirmed is not True:
                self._preview = None
                raise RecognitionRefused("Recognition requires explicit approval of the excerpt.")
            approval = _RecognitionApproval(preview)
            self._approval = approval
            return approval

    def _consume(self, approval: _RecognitionApproval) -> RecognitionPreview:
        with self._lock:
            if self._approval is not approval or self._attempted:
                raise RecognitionRefused("Use the current unused recognition approval.")
            self._approval = None
            self._preview = None
            preview = approval.preview
            try:
                source_size = preview.source.path.lstat().st_size
                current = (
                    capture_file_identity(preview.source.path)
                    if source_size == preview.source.size_bytes
                    else None
                )
            except (OSError, MetadataMutationError, ValueError) as exc:
                raise RecognitionRefused("The source changed or is unavailable.") from exc
            if current != preview.source:
                raise RecognitionRefused("The source changed after the excerpt was approved.")
            self._attempted = True
            return preview

    def recognize_with_fake(
        self,
        approval: _RecognitionApproval,
        recognize: Callable[[bytes], RecognitionMatch | None],
    ) -> SimulatedRecognitionEvidence:
        """Consume approval before handing only the approved WAV bytes to a local fake."""

        preview = self._consume(approval)
        match = recognize(preview.excerpt.wav_bytes)
        return SimulatedRecognitionEvidence(
            source=preview.source,
            clip_sha256=preview.excerpt.sha256_hex,
            quoted_charge=preview.quote,
            match=match,
        )


@dataclass(frozen=True, slots=True)
class RecognitionPricing:
    quote_microunits: int
    limit_microunits: int
    quote_source: str
    quote_date: str | None

    @classmethod
    def from_settings(
        cls, *, invoice_microunits: int | None, limit_microunits: int
    ) -> RecognitionPricing:
        if not 0 <= limit_microunits <= _MAX_COST_MICROUNITS:
            raise RecognitionRefused("Enter a valid spending limit in Settings.")
        if invoice_microunits is not None:
            if not 0 < invoice_microunits <= _MAX_COST_MICROUNITS:
                raise RecognitionRefused("Enter a positive invoice price in Settings.")
            return cls(invoice_microunits, limit_microunits, "Your prepaid invoice", None)
        return cls(
            AUDD_PUBLISHED_QUOTE_MICROUNITS,
            limit_microunits,
            AUDD_PUBLISHED_QUOTE_SOURCE,
            AUDD_PUBLISHED_QUOTE_DATE,
        )

    @property
    def charge(self) -> RecognitionCharge:
        return RecognitionCharge("USD", Decimal(self.quote_microunits) / 1_000_000)

    @property
    def quote_description(self) -> str:
        if self.quote_date is None:
            return self.quote_source
        return f"AudD's published quote before tax on {self.quote_date} ({self.quote_source})"


@dataclass(frozen=True, slots=True)
class PilotOffer:
    preview: RecognitionPreview
    pricing: RecognitionPricing
    remaining_microunits: int
    _track: RecognitionTrack
    _preflight: RecognitionPreflight
    _owner: RecognitionPilot


def read_recognition_evidence(sessions: SessionFactory, path: Path) -> RecognitionEvidence | None:
    """Read attributed evidence for the current inventory snapshot without contacting AudD."""

    with sessions() as session:
        return RecognitionRepository(session).evidence_for_path(path)


class RecognitionPilot:
    """Desktop-only audition and one immutable, prepaid attempt on an unresolved track."""

    def __init__(
        self,
        sessions: SessionFactory,
        *,
        consent_enabled: Callable[[], bool],
        network_enabled: Callable[[], bool],
        writer_allowed: Callable[[], bool],
        pricing: Callable[[], RecognitionPricing],
        decoder: ExcerptDecoder,
        make_submission: Callable[[bytes], Callable[[], AudDPrepaidReply]],
    ) -> None:
        self._sessions = sessions
        self._consent_enabled = consent_enabled
        self._network_enabled = network_enabled
        self._writer_allowed = writer_allowed
        self._pricing = pricing
        self._decoder = decoder
        self._make_submission = make_submission

    def _require_enabled_writer(self) -> None:
        if not self._consent_enabled():
            raise RecognitionRefused("AudD prepaid recognition is off.")
        if not self._network_enabled():
            raise RecognitionRefused("Allow online lookups in Network privacy to use AudD.")
        if not self._writer_allowed():
            raise RecognitionRefused("The desktop must hold the active database writer.")

    def _require_unidentified(
        self, path: Path, *, source_sha256: str | None = None
    ) -> RecognitionTrack:
        with self._sessions() as session:
            repository = RecognitionRepository(session)
            track = repository.get_track(path)
            if track is None or not track.unidentified:
                raise RecognitionRefused("Only an indexed, unidentified track can use recognition.")
            if repository.already_attempted(track, source_sha256=source_sha256):
                raise RecognitionRefused("This track has used its recognition attempt.")
        return track

    def prepare(
        self,
        path: Path,
        *,
        start_ms: int,
        length_ms: int,
    ) -> PilotOffer:
        self._require_enabled_writer()
        pricing = self._pricing()
        track = self._require_unidentified(path)
        with self._sessions() as session:
            held = RecognitionRepository(session).held_spending_microunits()
            if exceeds_ceiling(session, month_of(utc_now()), pricing.quote_microunits):
                raise RecognitionRefused(COMBINED_REFUSAL)
        remaining = max(0, pricing.limit_microunits - held)
        if remaining < pricing.quote_microunits:
            raise RecognitionRefused(
                "Spending limit for paid recognition does not cover this lookup. "
                f"The quote is US${pricing.charge.amount} from {pricing.quote_description}. "
                "Set a limit in Settings that covers the charge."
            )
        if track.size_bytes > _MAX_SOURCE_BYTES:
            raise RecognitionRefused(_SOURCE_LIMIT_MESSAGE)

        def check_source(source: PathIdentity) -> None:
            current = self._require_unidentified(source.path, source_sha256=source.sha256_hex)
            if track != current or not track.matches(source):
                raise RecognitionRefused(
                    "The indexed source changed. Rescan it before recognition."
                )

        preflight = RecognitionPreflight(
            track.path,
            cost_cap=pricing.charge,
            max_excerpt_ms=AUDD_MAX_EXCERPT_MS,
            decoder=self._decoder,
        )
        preview = preflight.prepare(
            start_ms=start_ms, length_ms=length_ms, quote=pricing.charge, check_source=check_source
        )
        return PilotOffer(preview, pricing, remaining, track, preflight, self)

    def submit(self, offer: PilotOffer, *, auditioned_and_approved: bool) -> RecognitionEvidence:
        if offer._owner is not self or offer.preview.quote != offer.pricing.charge:
            raise RecognitionRefused("Use the current unused recognition approval.")
        self._require_enabled_writer()
        if self._pricing() != offer.pricing:
            raise RecognitionRefused("The quote or spending limit changed. Review a new excerpt.")
        approval = offer._preflight.approve(offer.preview, confirmed=auditioned_and_approved)
        preview = offer._preflight._consume(approval)
        current = self._require_unidentified(
            preview.source.path, source_sha256=preview.source.sha256_hex
        )
        if current != offer._track:
            raise RecognitionRefused("The indexed source changed. Rescan it before recognition.")
        try:
            dispatch = self._make_submission(preview.excerpt.wav_bytes)
        except ValueError:
            raise RecognitionRefused(
                "AudD's prepaid credential or excerpt is unavailable."
            ) from None
        self._require_enabled_writer()
        if self._pricing() != offer.pricing:
            raise RecognitionRefused("The quote or spending limit changed. Review a new excerpt.")
        try:
            with PAID_REQUEST, self._sessions.begin() as session:
                if exceeds_ceiling(session, month_of(utc_now()), offer.pricing.quote_microunits):
                    raise RecognitionRefused(COMBINED_REFUSAL)
                reserved = RecognitionRepository(session).reserve(
                    offer._track,
                    source=preview.source,
                    clip_sha256=preview.excerpt.sha256_hex,
                    cost_microunits=offer.pricing.quote_microunits,
                    cost_cap_microunits=offer.pricing.limit_microunits,
                    quote_source=offer.pricing.quote_source,
                    quote_date=offer.pricing.quote_date,
                    currency=preview.quote.currency,
                    terms_version=AUDD_TERMS_VERSION,
                )
                if not reserved:
                    raise RecognitionRefused("The indexed source changed. No audio was sent.")
        except IntegrityError as exc:
            reason = str(exc.orig)
            if reason == "recognition spending limit reached":
                raise RecognitionRefused("Spending limit reached. No audio was sent.") from None
            if reason == "a recognition attempt is already reserved for this track":
                raise RecognitionRefused("This track has used its recognition attempt.") from None
            raise RecognitionRefused("The attempt could not be reserved.") from None
        except (SQLAlchemyError, WriterLeaseUnavailableError):
            raise RecognitionRefused(
                "The attempt could not be reserved. No audio was sent."
            ) from None

        try:
            if self._pricing() != offer.pricing:
                raise RecognitionRefused("The price or limit changed.")
            self._require_enabled_writer()
            with self._sessions() as session:
                if exceeds_ceiling(session, month_of(utc_now()), 0):
                    raise RecognitionRefused(COMBINED_REFUSAL)
        except (RecognitionRefused, SQLAlchemyError) as error:
            reason = (
                str(error) if isinstance(error, RecognitionRefused) else "Could not read Settings."
            )
            explanation = f"{reason} No audio was sent. This track's one attempt is used."
            try:
                self._save_outcome(offer._track, AudDPrepaidReply("unavailable", False))
            except (SQLAlchemyError, WriterLeaseUnavailableError):
                explanation += " The reserved charge could not be released."
            raise RecognitionRefused(explanation) from None
        reply = dispatch()
        try:
            evidence = self._save_outcome(offer._track, reply)
        except (SQLAlchemyError, WriterLeaseUnavailableError):
            raise RecognitionRefused(
                "The attempt was held but its result could not be saved."
            ) from None
        if evidence is None:
            raise RecognitionRefused("The attempt was held but its result is unavailable.")
        return evidence

    def _save_outcome(
        self, track: RecognitionTrack, reply: AudDPrepaidReply
    ) -> RecognitionEvidence | None:
        with self._sessions.begin() as session:
            repository = RecognitionRepository(session)
            repository.record_result(
                track,
                state=reply.state,
                charged=reply.charged,
                title=None if reply.match is None else reply.match.title,
                artist=None if reply.match is None else reply.match.artist,
            )
            return repository.read_evidence(track)

    def read_evidence(self, path: Path) -> RecognitionEvidence | None:
        return read_recognition_evidence(self._sessions, path)
