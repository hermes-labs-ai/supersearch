"""OpenCorporates and SEC EDGAR. Neither can be searched today.

The names stay registered, so that an existing command gets the reason instead of an
"unknown source" error. Nothing is requested. See ``unavailable`` in ``sources.py``.
"""


class OpenCorporatesSource:
    """OpenCorporates company register."""

    unavailable = (
        "OpenCorporates refuses searches without an API key (HTTP 401), and SuperSearch has no "
        "setting for one. Nothing was sent."
    )

    def search(self, query: str, max_results: int = 10) -> list[dict]:
        raise RuntimeError(self.unavailable)


class SECEdgarSource:
    """SEC EDGAR full-text search of company filings."""

    unavailable = (
        "the SEC refused SuperSearch's last test request (HTTP 403 on 2026-12-31), so the format "
        "of its answers could not be confirmed. Nothing was sent. Search at "
        "https://www.sec.gov/edgar/search/ instead."
    )

    def search(self, query: str, max_results: int = 10) -> list[dict]:
        raise RuntimeError(self.unavailable)
