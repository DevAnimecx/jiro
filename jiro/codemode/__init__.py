"""Code Mode compatibility (T10).

Code Mode is the interaction model where an agent writes code against a small
set of function stubs instead of receiving dozens of tool schemas up front. This
package gives Jiro three pieces for that model:

* :mod:`jiro.codemode.manifest` - generate Python and JavaScript stubs from the
  same MCP schemas Jiro already publishes
* :mod:`jiro.codemode.bridge` - a narrow JSON-RPC bridge to a running Jiro
  server, with an explicit tool allowlist and call budget
* :mod:`jiro.codemode.sandbox` - run agent-written code with capability
  restrictions, a step budget and captured output

No new dependencies and no new service. The bridge talks to the existing MCP
endpoint, so a Code Mode agent sees exactly the same tools as every other MCP
client.
"""

from jiro.codemode.bridge import (
    Bridge,
    BridgeDenied,
    BridgeError,
    BridgePolicy,
    HttpTransport,
    ToolFacade,
)
from jiro.codemode.manifest import (
    Manifest,
    Parameter,
    ToolSignature,
    build_manifest,
)
from jiro.codemode.sandbox import (
    SandboxPolicy,
    SandboxResult,
    SandboxTimeout,
    SandboxViolation,
    run_code,
    validate,
)

__all__ = [
    "Bridge",
    "BridgeDenied",
    "BridgeError",
    "BridgePolicy",
    "HttpTransport",
    "Manifest",
    "Parameter",
    "SandboxPolicy",
    "SandboxResult",
    "SandboxTimeout",
    "SandboxViolation",
    "ToolFacade",
    "ToolSignature",
    "build_manifest",
    "run_code",
    "validate",
]
