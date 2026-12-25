"""Linux x86-64 and ARM64 launcher: shared WPS/Control pipeline, no Qt/DPAPI.

The normal Linux entry re-bootstraps device identity before exposing local
HTTP endpoints or publishing the WPS add-in. No token is stored in plaintext.
"""

from __future__ import annotations

import os
import platform
import signal
import sys
import threading


def ensure_linux_compatibility() -> None:
    if sys.platform != "linux":
        raise RuntimeError("WPS_LINUX_REQUIRED")
    if platform.machine().lower() not in {"x86_64", "amd64", "aarch64", "arm64"}:
        raise RuntimeError("WPS_LINUX_ARCH_UNSUPPORTED")
    if os.geteuid() == 0:
        raise RuntimeError("WPS_LINUX_USER_SESSION_REQUIRED")


def run_linux_service(port: int = 0, *, api_factory=None, service=None) -> int:
    """Start the existing loopback Web+Control stack after local machine bootstrap.

    This is a foreground per-user service, not a system daemon. SIGTERM and
    SIGINT initiate the existing orderly shutdown and journal handling.
    """
    ensure_linux_compatibility()
    from . import main as wps_main
    from .machine_identity_runtime import MachineIdentityRuntime
    from .machine_identity import identify_machine
    from .platform_paths import wps_data_root
    from .public_api import WpsPublicApi

    os.umask(0o077)  # New SQLite/log/journal files must be private to the user.
    # This intentionally does not create directories or listen before bootstrap.
    api = (api_factory or WpsPublicApi)()
    account = identify_machine(api)
    if not account.get("machine_code"):
        raise RuntimeError("WPS_MACHINE_IDENTIFY_EMPTY")
    data_root = wps_data_root()
    data_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    data_root.chmod(0o700)
    runtime = MachineIdentityRuntime(account, api)
    stop = threading.Event()
    old_handlers = {}

    def request_stop(_signum, _frame):
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        old_handlers[sig] = signal.signal(sig, request_stop)
    try:
        (service or wps_main.start)(port, runtime, stop_event=stop)
    finally:
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
    return 0
