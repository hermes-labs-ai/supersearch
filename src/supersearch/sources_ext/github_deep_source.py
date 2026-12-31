import os
import time
import requests
from typing import Optional

from ..public_http import no_login
from ..sources import API_USER_AGENT, _expected_list, _public_only, _read_rows, _required
from ..trace import query_sent


class GitHubDeepSource:
    GITHUB_API = "https://api.github.com"
    RATE_LIMIT_SLEEP = 0.5

    def __init__(self):
        # A line break from copying the token would make the header invalid.
        self.token = "".join(os.environ.get("GITHUB_TOKEN", "").split()) or None
        self.headers = {
            "User-Agent": API_USER_AGENT,
            "Accept": "application/vnd.github.v3+json",
        }
        self.rate_limited = False
        self._errors: list[str] = []

    def _get(self, url: str, params: Optional[dict] = None, token: Optional[str] = None) -> requests.Response:
        """One request, without a login unless a token is given.

        A redirect is not followed. It could lead to a repository that is not public.
        """
        time.sleep(self.RATE_LIMIT_SLEEP)
        headers = {**self.headers, "Authorization": f"token {token}"} if token else self.headers
        return requests.get(
            url, params=params, headers=headers, auth=no_login, allow_redirects=False, timeout=10
        )

    def search(self, query: str, max_results: int = 10) -> dict:
        """
        Search GitHub repos matching query, then fetch issues + README from top-3.
        Returns combined results with source_type populated.

        Only the search uses the token. A repository can turn private or move right after it,
        so the details are requested as a stranger would. GitHub allows 60 such requests an hour.
        """
        results: list[dict] = []
        self.rate_limited = False
        self._errors = []

        # Step 1: Search repos. A login can also see private ones, which must stay out.
        if self.token:
            query += " is:public"
        repo_params = {
            "q": query,
            "sort": "stars",
            "order": "desc",
            "per_page": 3,
        }

        try:
            query_sent(query)
            resp = self._get(f"{self.GITHUB_API}/search/repositories", repo_params, self.token)

            if resp.status_code == 429:
                self.rate_limited = True
                return {"results": results, "rate_limited": True}

            resp.raise_for_status()
            data = resp.json()
            # Checked here, so that nothing more is requested about a private repository.
            repos = _read_rows(
                _public_only(_expected_list(data, "items", total="total_count")),
                lambda repo: (_required(repo["owner"], "login"), _required(repo, "name")),
                3,
            )
            if data.get("incomplete_results"):
                self._errors.append("GitHub stopped at its own time limit, so matches may be missing")
        except Exception as e:
            return {"results": [], "error": str(e), "rate_limited": False}

        # Step 2: For each repo, fetch issues + README. GitHub's wiki lives in
        # a separate repository, not at /repos/{owner}/{repo}/contents/wiki.
        # That endpoint usually returns 404 and cost three serial requests.
        for owner, repo_name in repos:
            for fetch in (self._fetch_issues, self._fetch_readme):
                if len(results) < max_results and not self.rate_limited:
                    results.extend(fetch(owner, repo_name))

        response = {
            "results": results[:max_results],
            "rate_limited": self.rate_limited,
        }
        if self._errors:
            response["error"] = "; ".join(self._errors)
        return response

    def search_issues(self, query: str, max_results: int = 10) -> dict:
        """
        Search GitHub issues directly via /search/issues.
        More targeted when you know what you're looking for.
        """
        params = {
            "q": query,
            "sort": "updated",
            "order": "desc",
            "per_page": max_results,
        }

        try:
            # An issue does not say whether its repository is private, so search logged out.
            resp = self._get(f"{self.GITHUB_API}/search/issues", params)

            if resp.status_code == 429:
                self.rate_limited = True
                return {"results": [], "rate_limited": True}

            resp.raise_for_status()
            issues = _expected_list(resp.json(), "items", total="total_count")
        except Exception as e:
            return {"results": [], "error": str(e), "rate_limited": False}

        return {
            "results": _read_rows(issues, self._read_issue),
            "rate_limited": self.rate_limited,
        }

    @staticmethod
    def _read_issue(issue: dict) -> dict:
        return {
            "title": issue.get("title") or "",
            "url": _required(issue, "html_url"),
            "snippet": (issue.get("body") or "")[:200],
            "source_type": "issue",
        }

    def _detail(self, what: str, path: str, params: Optional[dict] = None) -> Optional[requests.Response]:
        """Request one detail of a repository without a login, or say why there is none.

        Messages do not name the repository, because it may no longer be public.
        """
        try:
            resp = self._get(f"{self.GITHUB_API}/repos/{path}", params)
        except Exception as e:
            self._errors.append(f"{what} request failed: {type(e).__name__}")
            return None
        status = resp.status_code
        if status == 200:
            return resp
        if status == 429 or (
            status == 403
            and (resp.headers.get("X-RateLimit-Remaining") == "0" or resp.headers.get("Retry-After"))
        ):
            self.rate_limited = True
            self._errors.append(
                "GitHub's limit for requests without a login is used up (60 an hour), so the "
                "remaining issues and READMEs were left out"
            )
        elif 300 <= status < 400:
            self._errors.append(
                f"{what} request was redirected and not followed: the repository may have moved "
                "or may no longer be public"
            )
        elif not (status == 404 and what == "README"):  # Many repositories have none.
            self._errors.append(f"{what} request returned HTTP {status}")
        return None

    def _fetch_readme(self, owner: str, repo: str) -> list:
        resp = self._detail("README", f"{owner}/{repo}/readme")
        if resp is None:
            return []
        try:
            link = _required(resp.json(), "download_url", "html_url")
        except Exception:
            self._errors.append("A README answer could not be read")
            return []
        return [{
            "title": f"README: {repo}",
            "url": f"https://github.com/{owner}/{repo}#readme",
            "snippet": link,
            "source_type": "readme",
        }]

    def _fetch_issues(self, owner: str, repo: str) -> list:
        """Fetch top issues from a repo."""
        params = {"state": "all", "per_page": 5, "sort": "updated"}
        resp = self._detail("Issue", f"{owner}/{repo}/issues", params)
        if resp is None:
            return []
        try:
            issues = resp.json()
            if not isinstance(issues, list):
                issues = _expected_list(issues, "issues")
        except Exception as e:
            self._errors.append(f"Issue answer could not be read: {e}")
            return []
        return _read_rows(issues, self._read_issue)

    def fetch(self, url: str) -> Optional[str]:
        """Fetch content from a github.com URL (issue, wiki page, or PR)."""
        if not url.startswith("https://github.com/"):
            return None

        try:
            resp = self._get(url)
            resp.raise_for_status()
            if resp.status_code != 200:
                raise ValueError(f"HTTP {resp.status_code}, and redirects are not followed")
            return resp.text
        except Exception as e:
            return f"Error fetching {url}: {str(e)}"
