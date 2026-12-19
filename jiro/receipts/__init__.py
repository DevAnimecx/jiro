"""Jiro 0.6.3 "Receipts": verified answers, evidence packets, provenance ledger."""

from .claims import evaluate_claim, split_claims
from .ledger import (
    ProvenanceLedger,
    verify_audit_pack,
    verify_jsonl,
)
from .packet import (
    REFUSAL_ANSWER,
    build_evidence_packet,
    build_refusal_packet,
    compute_packet_hash,
    finalize_packet,
    packet_summary,
    verify_packet_hash,
)
from .service import (
    ReceiptsError,
    ReceiptsNotFound,
    ReceiptsService,
    ReceiptsValidationError,
)
from .store import ReceiptsStore
from .util import (
    PACKET_DISCLAIMER,
    RECEIPTS_SCHEMA,
    REFUSAL_PREFIX,
)

__all__ = [
    "PACKET_DISCLAIMER",
    "RECEIPTS_SCHEMA",
    "REFUSAL_ANSWER",
    "REFUSAL_PREFIX",
    "ProvenanceLedger",
    "ReceiptsError",
    "ReceiptsNotFound",
    "ReceiptsService",
    "ReceiptsStore",
    "ReceiptsValidationError",
    "build_evidence_packet",
    "build_refusal_packet",
    "compute_packet_hash",
    "evaluate_claim",
    "finalize_packet",
    "packet_summary",
    "split_claims",
    "verify_audit_pack",
    "verify_jsonl",
    "verify_packet_hash",
]
