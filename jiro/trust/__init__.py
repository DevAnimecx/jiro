"""Source trust graph and reputation (T9).

Public surface:

* :class:`~jiro.trust.graph.TrustEngine` - the store and graph behind one API
* :class:`~jiro.trust.graph.TrustGraph` - domain nodes and corroboration edges
* :func:`~jiro.trust.signal.derive_signals` - the four evidence signals
* :func:`~jiro.trust.report.build_report` - ranked domains with intervals
"""

from jiro._lazy import lazy_exports

lazy_exports(globals(), {
    "TrustEdge": "jiro.trust.graph",
    "TrustEngine": "jiro.trust.graph",
    "TrustGraph": "jiro.trust.graph",
    "ReportEntry": "jiro.trust.report",
    "TrustReport": "jiro.trust.report",
    "beta_interval": "jiro.trust.report",
    "build_report": "jiro.trust.report",
    "DomainSignal": "jiro.trust.signal",
    "Relation": "jiro.trust.signal",
    "SignalReport": "jiro.trust.signal",
    "SourceClaim": "jiro.trust.signal",
    "derive_signals": "jiro.trust.signal",
})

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
