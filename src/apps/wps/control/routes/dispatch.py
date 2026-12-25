"""WPS Control routing compatibility facade.

The canonical request-domain owners are bridge.py and business.py;
this module preserves historic imports and dispatch method contracts.
"""

from .bridge import dispatch_bridge_request as dispatch_bridge_request
from .business import dispatch_business as dispatch_business

__all__ = ["dispatch_bridge_request", "dispatch_business"]
