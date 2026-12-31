"""Requests for public pages. They must never carry a login.

``requests`` adds a login from ``~/.netrc`` or ``$NETRC`` by itself: to a request without
one, in place of a header the caller set, and again after each redirect. People keep GitHub
tokens in that file. A page read with such a login may be private.
"""

from __future__ import annotations

from typing import Any

import requests


def no_login(request: requests.PreparedRequest) -> requests.PreparedRequest:
    """Pass as ``auth=`` to keep stored logins out. A header set by the caller stays.

    This covers the first request only, so do not follow redirects with it.
    """
    return request


class _Session(requests.Session):
    def rebuild_auth(
        self, prepared_request: requests.PreparedRequest, response: requests.Response
    ) -> None:
        prepared_request.headers.pop("Authorization", None)


def get(url: str, **options: Any) -> requests.Response:
    """Like ``requests.get``, but without a stored login, also after a redirect."""
    with _Session() as session:
        return session.get(url, auth=no_login, **options)
