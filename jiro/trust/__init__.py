"""Source trust graph and reputation (T9).

Public surface:

* :class:`~jiro.trust.graph.TrustEngine` - the store and graph behind one API
* :class:`~jiro.trust.graph.TrustGraph` - domain nodes and corroboration edges
* :func:`~jiro.trust.signal.derive_signals` - the four evidence signals
* :func:`~jiro.trust.report.build_report` - ranked domains with intervals
"""

from jiro.trust.graph import TrustEdge, TrustEngine, TrustGraph
from jiro.trust.report import ReportEntry, TrustReport, beta_interval, build_report
from jiro.trust.signal import (
    DomainSignal,
    Relation,
    SignalReport,
    SourceClaim,
    derive_signals,
)

__all__ = [
    "DomainSignal",
    "Relation",
    "ReportEntry",
    "SignalReport",
    "SourceClaim",
    "TrustEdge",
    "TrustEngine",
    "TrustGraph",
    "TrustReport",
    "beta_interval",
    "build_report",
    "derive_signals",
]
