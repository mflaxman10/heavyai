"""Thread-safe connection pooling for heavyai Connections."""

import contextlib
import queue
import threading

from thrift.transport.TTransport import TTransportException
from heavydb.exceptions import InterfaceError, OperationalError

from .connection import connect

# Exceptions that mean the connection itself is broken: a checked-out
# connection that raised one of these is discarded, not released.
_DISCARD_ERRORS = (TTransportException, OperationalError, InterfaceError)


class Pool:
    """Pool of heavyai Connections.

    Parameters
    ----------
    size: int
        Maximum number of connections (default 4).
    validate: bool
        If True, pooled connections are liveness-checked with a thrift
        ``get_version()`` call on acquire; dead connections are discarded
        and replaced.  Default False — pooled connections are returned
        as-is and callers ``discard()`` on failure.
    connect_kwargs: dict
        Keyword arguments forwarded to `heavyai.connect` for each new
        connection (uri=..., user=..., etc.).

    Examples
    --------
    >>> pool = Pool(4, uri="heavydb://admin:pw@host:6274/db")
    >>> with pool() as con:
    ...     con.get_tables()
    """

    def __init__(self, size=4, validate=False, **connect_kwargs):
        if size < 1:
            raise ValueError("Pool size must be >= 1")
        self._size = size
        self._validate = validate
        self._connect_kwargs = connect_kwargs
        # idle holds at most `size` connections; _slots bounds the total
        # number of live connections (idle + checked out).
        self._idle = queue.LifoQueue(maxsize=size)
        self._slots = threading.BoundedSemaphore(size)
        self._closed = threading.Event()

    # ---------------------------------------------------------- internal
    def _new(self):
        return connect(**self._connect_kwargs)

    @staticmethod
    def _is_live(con):
        """Cheap liveness probe via the thrift client."""
        try:
            con._client.get_version()
        except Exception:
            return False
        return True

    @staticmethod
    def _close_quietly(con):
        close = getattr(con, "close", None)
        if close is not None:
            try:
                close()
            except Exception:
                pass

    # ------------------------------------------------------------ public
    def acquire(self, timeout=None):
        """Return a Connection, creating one on demand.

        Blocks while `size` connections are checked out.  If `timeout`
        (seconds) elapses first, raises InterfaceError.
        """
        if not self._slots.acquire(timeout=timeout):
            raise InterfaceError("Pool.acquire timed out")
        try:
            if self._closed.is_set():
                raise InterfaceError("Pool is closed")
            while True:
                try:
                    con = self._idle.get_nowait()
                except queue.Empty:
                    # slot already held; create a fresh connection
                    return self._new()
                if not self._validate or self._is_live(con):
                    return con
                # dead pooled connection: drop it and retry — the slot
                # stays ours, so the loop either finds a live idle con
                # or falls through to _new().
                self._close_quietly(con)
        except Exception:
            self._slots.release()
            raise

    def release(self, con):
        """Return a connection to the pool."""
        if con is None:
            return
        if self._closed.is_set():
            # pool is closed: close instead of re-pooling
            self._close_quietly(con)
        else:
            try:
                self._idle.put_nowait(con)
            except queue.Full:  # unreachable: _slots bounds idle too
                self._close_quietly(con)
        self._slots.release()

    def discard(self, con):
        """Drop a broken connection: close it and free its pool slot."""
        if con is None:
            return
        self._close_quietly(con)
        self._slots.release()

    @contextlib.contextmanager
    def __call__(self):
        """Context manager yielding an acquired connection.

        On a transport/thrift or heavydb OperationalError/InterfaceError
        the connection is discarded (it is broken); on any other
        exception or on clean exit it is released back to the pool.
        """
        con = self.acquire()
        try:
            yield con
        except _DISCARD_ERRORS:
            self.discard(con)
            raise
        except BaseException:
            self.release(con)
            raise
        else:
            self.release(con)

    def close(self):
        """Close the pool and all idle connections.

        Checked-out connections are closed when they are released or
        discarded; further acquire() calls raise InterfaceError.
        """
        self._closed.set()
        while True:
            try:
                con = self._idle.get_nowait()
            except queue.Empty:
                break
            self._close_quietly(con)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
