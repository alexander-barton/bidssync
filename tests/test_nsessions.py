"""Tests for bidssync.nsessions module."""

import threading

from bidssync.nsessions import XNATConnection


class TestXNATConnection:
    def test_creates_session(self):
        conn = XNATConnection(host="https://example.org", jsessionid="ABC123")
        session = conn.get_session()
        assert session is not None
        assert session.cookies.get("JSESSIONID") == "ABC123"

    def test_session_is_thread_local(self):
        conn = XNATConnection(host="https://example.org", jsessionid="ABC123")
        main_session = conn.get_session()

        other_session = [None]

        def worker():
            other_session[0] = conn.get_session()

        t = threading.Thread(target=worker)
        t.start()
        t.join()

        # Different threads should get different session objects
        assert other_session[0] is not main_session

    def test_same_thread_reuses_session(self):
        conn = XNATConnection(host="https://example.org", jsessionid="ABC123")
        s1 = conn.get_session()
        s2 = conn.get_session()
        assert s1 is s2
