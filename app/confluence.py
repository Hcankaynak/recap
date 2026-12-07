"""Confluence REST API (v1 content API: works on Data Center/Server and Cloud)."""

from __future__ import annotations

import httpx

from .config import ConfluenceConfig, httpx_verify
from .http import UpstreamError, with_retries


class ConfluenceError(RuntimeError):
    pass


class Confluence:
    def __init__(self, cfg: ConfluenceConfig):
        if not cfg.base_url:
            raise ConfluenceError("confluence.base_url is not configured")
        self.cfg = cfg
        headers = {"Accept": "application/json", "X-Atlassian-Token": "no-check"}
        auth = None
        if cfg.auth == "bearer":
            headers["Authorization"] = f"Bearer {cfg.token}"
        else:
            auth = (cfg.username, cfg.token)
        self.base = cfg.base_url.rstrip("/")
        self.client = httpx.Client(
            base_url=self.base + "/rest/api",
            headers=headers,
            auth=auth,
            timeout=cfg.timeout,
            verify=httpx_verify(cfg.verify_ssl),
        )

    def _call(self, method: str, path: str, **kw) -> dict:
        try:
            resp = with_retries(lambda: self.client.request(method, path, **kw), 2, f"Confluence {method} {path}")
        except UpstreamError as e:
            hint = ""
            if e.status in (401, 403):
                hint = " (check confluence.auth / token and that the user may post blogs in this space)"
            elif e.status == 400 and "title" in e.body.lower():
                hint = " (a blog post with this title may already exist for this date; change the title)"
            raise ConfluenceError(f"{e}{hint}") from e
        return resp.json() if resp.content else {}

    def _url(self, data: dict) -> str:
        links = data.get("_links", {})
        base = links.get("base") or self.base
        return base + links.get("webui", "")

    def publish_blog(
        self,
        title: str,
        storage_html: str,
        space: str,
        labels: list[str],
        existing_id: str = "",
    ) -> tuple[str, str]:
        """Create (or update, if existing_id) a blog post. Returns (content_id, url)."""
        body = {
            "type": "blogpost",
            "title": title,
            "space": {"key": space},
            "body": {"storage": {"value": storage_html, "representation": "storage"}},
        }
        if existing_id:
            current = self._call("GET", f"/content/{existing_id}", params={"expand": "version"})
            body["version"] = {"number": current["version"]["number"] + 1}
            data = self._call("PUT", f"/content/{existing_id}", json=body)
        else:
            data = self._call("POST", "/content", json=body)
        content_id = str(data["id"])
        clean = [l.strip().lower().replace(" ", "-") for l in labels if l.strip()]
        if clean:
            self._call(
                "POST",
                f"/content/{content_id}/label",
                json=[{"prefix": "global", "name": l} for l in clean],
            )
        return content_id, self._url(data)

    def check(self) -> str:
        data = self._call("GET", "/space", params={"limit": 1})
        return f"ok ({data.get('size', 0)}+ spaces visible)"

    def close(self) -> None:
        self.client.close()
