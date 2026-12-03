import hashlib
import html
import logging
import re
from typing import Any, List, Optional
from urllib.parse import ParseResult, urlparse

import httpx

from packages.contracts.base import utc_now
from packages.contracts.job import JobSourceType, RawJobPayload
from services.api.config import settings
from services.api.services.job_adapters.base import BaseJobSourceAdapter

logger = logging.getLogger("agentflow.adapters.tavily")


class TavilyJobSourceAdapter(BaseJobSourceAdapter):
    """Discover public job-posting pages through Tavily Search."""

    source_id = "src_tavily_01"
    source_name = "tavily"
    source_type = JobSourceType.API
    rate_limit_per_minute = 30
    base_url = "https://api.tavily.com/search"

    def __init__(self, api_key: Optional[str] = None, timeout: float = 20.0):
        self.api_key = settings.tavily_api_key if api_key is None else api_key
        self.timeout = timeout

    async def is_available(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    async def fetch_raw_jobs(
        self,
        query: Optional[str] = None,
        location: Optional[str] = None,
        limit: int = 20,
    ) -> List[RawJobPayload]:
        if limit <= 0:
            return []
        if not await self.is_available():
            raise RuntimeError("Tavily is not configured; set TAVILY_API_KEY on the API server.")

        search_terms = [query.strip() if query and query.strip() else "open positions"]
        search_terms.append("jobs hiring careers")
        if location and location.strip():
            search_terms.append(location.strip())

        payload = {
            "api_key": self.api_key.strip(),
            "query": " ".join(search_terms),
            "search_depth": "basic",
            "topic": "general",
            "max_results": min(max(limit, 1), 20),
            "include_answer": False,
            "include_raw_content": "text",
            "include_published_date": True,
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(self.base_url, json=payload)

        if response.is_error:
            logger.warning("Tavily Search returned HTTP %s.", response.status_code)
            raise RuntimeError(f"Tavily Search failed with HTTP {response.status_code}.")

        data = response.json()
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise RuntimeError("Tavily Search returned an invalid results payload.")

        retrieved_at = utc_now()
        jobs: List[RawJobPayload] = []
        for result in results:
            if not isinstance(result, dict):
                continue

            title = self._clean_text(str(result.get("title") or ""))
            url = str(result.get("url") or "").strip()
            parsed_url = urlparse(url)
            if not title or parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
                continue

            description = self._clean_text(
                str(result.get("raw_content") or result.get("content") or "")
            )
            if not description:
                description = title

            source_job_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
            jobs.append(
                RawJobPayload(
                    source_name=self.source_name,
                    source_job_id=source_job_id,
                    source_url=url,
                    title=title,
                    organization=self._organization_from_url(parsed_url),
                    location_raw=self._extract_location(description),
                    description_raw=description[:8000],
                    destination_url=url,
                    retrieved_at=retrieved_at,
                    extra_metadata={
                        "domain": parsed_url.hostname.lower(),
                        "search_score": result.get("score"),
                        "source_published_date": result.get("published_date"),
                    },
                )
            )
            if len(jobs) >= limit:
                break

        return jobs

    @staticmethod
    def _clean_text(value: str) -> str:
        unescaped = html.unescape(value)
        without_tags = re.sub(r"<[^>]+>", " ", unescaped)
        return re.sub(r"\s+", " ", without_tags).strip()

    @staticmethod
    def _organization_from_url(parsed_url: ParseResult) -> str:
        host_parts = (parsed_url.hostname or "").lower().removeprefix("www.").split(".")
        path_parts = [part for part in parsed_url.path.split("/") if part]

        if host_parts[-2:] in (["greenhouse", "io"], ["lever", "co"], ["ashbyhq", "com"]):
            if path_parts:
                company = path_parts[0]
            else:
                company = host_parts[0]
        else:
            company_parts = [part for part in host_parts if part not in {"jobs", "careers", "boards", "apply"}]
            company = company_parts[0] if company_parts else host_parts[0]

        return re.sub(r"[-_]+", " ", company).strip().title() or "Unknown Organization"

    @staticmethod
    def _extract_location(description: str) -> Optional[str]:
        match = re.search(
            r"(?:location|work location|based in)\s*[:\-]\s*([^\n|.;]{2,100})",
            description,
            re.IGNORECASE,
        )
        return match.group(1).strip(" .,-") if match else None
