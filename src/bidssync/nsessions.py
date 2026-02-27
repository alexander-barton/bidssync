"""Shared requests.Session setup with retry logic and thread-local storage."""

import threading
from dataclasses import dataclass

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

_thread_local = threading.local()


@dataclass
class XNATConnection:
    """XNAT connection parameters."""
    host: str
    jsessionid: str

    def get_session(self) -> requests.Session:
        """Get or create a thread-local requests session with retry logic."""
        if not hasattr(_thread_local, "session"):
            session = requests.Session()
            session.cookies.set("JSESSIONID", self.jsessionid)

            retry_strategy = Retry(
                total=3,
                backoff_factor=1,
                status_forcelist=[429, 500, 502, 503, 504],
                allowed_methods=["GET", "PUT", "POST", "DELETE"],
            )
            adapter = HTTPAdapter(max_retries=retry_strategy)
            session.mount("http://", adapter)
            session.mount("https://", adapter)

            _thread_local.session = session

        return _thread_local.session
