import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

import httpx

from services.api.config import settings

logger = logging.getLogger("agentflow.groq")

DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
GROQ_API_BASE_URL = "https://api.groq.com/openai/v1"


class GroqClient:
    """
    Client for interacting with open-weight models hosted via Groq Cloud's
    OpenAI-compatible API (`qwen/qwen3.8-27b` by default).

    Gracefully falls back to deterministic logic if the key is unconfigured,
    rate-limited, or network requests time out/fail. Never logs API keys.
    """

    def __init__(
        self,
        token: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 45.0,
    ):
        self._explicit_token = token is not None
        if token is not None:
            self.token = token.strip()
        else:
            self.token = (
                settings.groq_api_key
                or os.getenv("GROQ_API_KEY")
                or ""
            ).strip()
        self.model = (
            model
            or settings.groq_model_name
            or os.getenv("GROQ_MODEL_NAME")
            or DEFAULT_GROQ_MODEL
        )
        self.timeout = timeout
        self.base_url = GROQ_API_BASE_URL

    @property
    def is_configured(self) -> bool:
        """
        Check if a Groq API key is active.
        During automated `ENVIRONMENT=testing` runs without an explicit token argument,
        returns False so unit tests stay deterministic and never hit external APIs.
        """
        if not self._explicit_token and settings.environment == "testing":
            return False
        return bool(self.token and self.token.strip())

    def _get_headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token.strip()}"
        return headers

    @staticmethod
    def _clean_json_text(raw_content: str) -> str:
        clean = re.sub(r"^```(?:json)?\s*", "", raw_content.strip(), flags=re.MULTILINE)
        return re.sub(r"\s*```$", "", clean, flags=re.MULTILINE).strip()

    async def extract_structured_resume(
        self, raw_text: str, timeout_override: Optional[float] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Extract structured CandidateProfile JSON using an open-weight Groq model.
        Returns parsed dictionary or None when unconfigured, unreachable, or invalid JSON.
        """
        if not self.is_configured:
            logger.info("Groq API key inactive; falling back to deterministic extractor.")
            return None

        from services.api.services.security import default_model_budget

        est_tokens = default_model_budget.estimate_tokens(raw_text[:5000])
        allowed, reason = default_model_budget.can_consume("global", est_tokens)
        if not allowed:
            logger.warning("Groq resume extraction skipped due to model budget: %s", reason)
            return None

        prompt = (
            "You are an expert resume parsing system. Parse the following resume text into a valid JSON object.\n"
            "Strict JSON schema:\n"
            "{\n"
            '  "full_name": "string",\n'
            '  "email": "string or null",\n'
            '  "phone": "string or null",\n'
            '  "primary_location": "string or null",\n'
            '  "work_modes": ["remote" | "hybrid" | "onsite"],\n'
            '  "target_job_titles": ["string"],\n'
            '  "total_years_experience": number or null,\n'
            '  "work_authorization": "string or null",\n'
            '  "notice_period_days": number or null,\n'
            '  "target_salary_min": number or null,\n'
            '  "preferred_sectors": ["string"],\n'
            '  "skills": [{"name": "string", "category": "string", "years_experience": number, "raw_snippet": "string"}],\n'
            '  "experience": [{"company": "string", "title": "string", "location": "string", "start_date": "string", "end_date": "string", "is_current": boolean, "highlights": ["string"], "raw_snippet": "string"}],\n'
            '  "education": [{"institution": "string", "degree": "string", "field_of_study": "string", "graduation_year": number, "raw_snippet": "string"}]\n'
            "}\n\n"
            "Resume Text:\n"
            f"{raw_text[:5000]}\n\n"
            "Output valid JSON only without markdown fences or extra text:"
        )

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a precise resume extraction system. Never invent employers, dates, or credentials. Output valid JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.1,
            "max_tokens": 1600,
        }

        timeout = timeout_override or self.timeout
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._get_headers(),
                    json=payload,
                )

            if response.status_code != 200:
                logger.warning("Groq resume extraction returned HTTP %s.", response.status_code)
                return None

            data = response.json()
            usage = data.get("usage") or {}
            choices = data.get("choices", [])
            if not choices:
                return None

            raw_content = choices[0].get("message", {}).get("content", "").strip()
            default_model_budget.record_usage(
                "global",
                prompt_tokens=int(usage.get("prompt_tokens") or est_tokens),
                completion_tokens=int(
                    usage.get("completion_tokens")
                    or default_model_budget.estimate_tokens(raw_content)
                ),
            )
            if not raw_content:
                return None

            parsed = json.loads(self._clean_json_text(raw_content))
            return parsed if isinstance(parsed, dict) else None
        except httpx.TimeoutException:
            logger.warning("Groq API call timed out after %s seconds.", timeout)
            return None
        except Exception as exc:
            logger.warning("Groq resume extraction encountered error (%s).", type(exc).__name__)
            return None

    async def generate_text(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        max_tokens: int = 512,
        temperature: float = 0.2,
    ) -> Optional[str]:
        """Generate text completions via Groq open-weight Llama models."""
        if not self.is_configured:
            return None

        from services.api.services.security import default_model_budget

        est_tokens = default_model_budget.estimate_tokens(f"{system_prompt or ''}\n{prompt}")
        allowed, reason = default_model_budget.can_consume("global", est_tokens)
        if not allowed:
            logger.warning("Groq generate_text skipped due to model budget: %s", reason)
            return None

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                res = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._get_headers(),
                    json=payload,
                )
            if res.status_code == 200:
                data = res.json()
                usage = data.get("usage") or {}
                choices = data.get("choices", [])
                if choices:
                    text = choices[0].get("message", {}).get("content", "").strip()
                    default_model_budget.record_usage(
                        "global",
                        prompt_tokens=int(usage.get("prompt_tokens") or est_tokens),
                        completion_tokens=int(
                            usage.get("completion_tokens")
                            or default_model_budget.estimate_tokens(text)
                        ),
                    )
                    return text
            else:
                logger.warning("Groq generate_text failed with HTTP %s.", res.status_code)
            return None
        except Exception as exc:
            logger.warning("Groq generate_text encountered error (%s).", type(exc).__name__)
            return None

    async def generate_job_search_queries(
        self,
        profile: Dict[str, Any],
        max_queries: int = 3,
    ) -> List[str]:
        """
        Build targeted web job-search queries from a confirmed CandidateProfile.
        Uses Groq when configured to synthesize focused role + skill + work-mode queries,
        with deterministic profile-based query construction as fallback.
        """
        titles = [
            str(t).strip()
            for t in (profile.get("target_job_titles") or [])
            if str(t).strip()
        ]
        raw_skills = profile.get("skills") or []
        skills: List[str] = []
        for s in raw_skills:
            if isinstance(s, dict) and s.get("name"):
                skills.append(str(s["name"]).strip())
            elif isinstance(s, str) and s.strip():
                skills.append(s.strip())

        location = str(profile.get("primary_location") or "").strip()
        work_modes = [str(w).strip() for w in (profile.get("work_modes") or []) if str(w).strip()]

        fallback_queries: List[str] = []
        primary_title = titles[0] if titles else "Software Engineer"
        top_skills = " ".join(skills[:3])
        if primary_title or top_skills:
            q1 = f"{primary_title} {top_skills}".strip()
            if location and "flexible" not in location.lower():
                q1 = f"{q1} {location}"
            fallback_queries.append(q1)
        if len(titles) > 1:
            fallback_queries.append(f"{titles[1]} {' '.join(skills[:2])}".strip())
        elif work_modes:
            fallback_queries.append(f"{primary_title} {work_modes[0]}".strip())

        fallback_queries = [q for q in fallback_queries if q][:max_queries] or [
            "Software Engineer Python"
        ]

        if not self.is_configured:
            return fallback_queries

        prompt = (
            "Given this verified candidate profile, generate up to "
            f"{max_queries} concise web search queries to discover real open job postings.\n"
            f"Target titles: {titles[:4]}\n"
            f"Verified skills: {skills[:8]}\n"
            f"Location: {location or 'Any'}\n"
            f"Preferred work modes: {work_modes[:3]}\n\n"
            'Return JSON array of strings only, e.g. ["Senior Backend Engineer Python Remote"].'
        )
        raw = await self.generate_text(
            prompt=prompt,
            system_prompt="You generate concise, factual job search queries as a JSON array of strings.",
            max_tokens=180,
            temperature=0.1,
        )
        if not raw:
            return fallback_queries

        try:
            parsed = json.loads(self._clean_json_text(raw))
            if isinstance(parsed, list):
                cleaned = [str(item).strip() for item in parsed if str(item).strip()]
                if cleaned:
                    return cleaned[:max_queries]
        except Exception:
            pass
        return fallback_queries

    async def extract_company_insights(
        self,
        company_name: str,
        role_title: Optional[str],
        source_excerpts: List[str],
    ) -> Optional[Dict[str, List[str]]]:
        """
        Synthesize tech stack, culture, and milestones strictly from retrieved
        allowlisted Tavily web excerpts (never inventing external facts).
        """
        if not self.is_configured or not source_excerpts:
            return None

        joined = "\n---\n".join(ex[:800] for ex in source_excerpts[:6])
        prompt = (
            f"Summarize verifiable facts about '{company_name}' "
            f"(for role: {role_title or 'Engineering'}) strictly from the source excerpts below.\n"
            'Return JSON object: {"tech_stack": [str], "culture": [str], "milestones": [str]}.\n\n'
            f"Excerpts:\n{joined}"
        )
        raw = await self.generate_text(
            prompt=prompt,
            system_prompt="You summarize only facts explicitly grounded in provided excerpts. Output valid JSON only.",
            max_tokens=400,
            temperature=0.1,
        )
        if not raw:
            return None

        try:
            parsed = json.loads(self._clean_json_text(raw))
            if isinstance(parsed, dict):
                return {
                    "tech_stack": [str(x) for x in (parsed.get("tech_stack") or []) if str(x).strip()][:6],
                    "culture": [str(x) for x in (parsed.get("culture") or []) if str(x).strip()][:5],
                    "milestones": [str(x) for x in (parsed.get("milestones") or []) if str(x).strip()][:5],
                }
        except Exception:
            pass
        return None
