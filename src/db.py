"""
db — database shim.

The open-source pipeline is database-free. The original code wrapped cost
logging in `with transaction(conn): ...`; this provides a no-op context manager
so those call sites keep working without a real connection. `transaction(None)`
(the autopilot default) simply yields and does nothing.

If you add a real DB, replace `transaction` with one that BEGINs/COMMITs and
ROLLBACKs on error against your connection.
"""
from __future__ import annotations

from contextlib import contextmanager


@contextmanager
def transaction(conn=None):
    """No-op transaction context. Yields the connection unchanged."""
    yield conn
