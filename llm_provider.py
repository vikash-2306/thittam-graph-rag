"""Groq primary and Gemini fallback. No network activity on import."""
import math
import os
import time
from contextlib import aclosing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from threading import Lock

from rate_limits import quota_kind

PROVIDERS = ("auto", "groq", "gemini")
_selection = ContextVar("thittam_provider", default=None)
_observations = ContextVar("thittam_calls", default=None)


@contextmanager
def provider_scope(mode, calls):
    """Propagate one evaluation's policy and sanitized telemetry into LangGraph."""
    if mode not in PROVIDERS:
        raise ValueError("Unknown provider")
    selection = _selection.set(mode)
    observation = _observations.set(calls)
    try:
        yield
    finally:
        _selection.reset(selection)
        _observations.reset(observation)


class ProviderError(Exception):
    """Safe to display. Provider error bodies must never leave the adapter."""
    def __init__(self, code=None, delay=None, quota=None):
        self.status_code = code
        self.delay = delay
        self.quota = quota
        if code == 429:
            message = "The language service reached its usage limit."
        elif code in (401, 403):
            message = "The language service could not authenticate. Check provider configuration."
        else:
            message = "The language service is temporarily unavailable."
        if delay:
            message += f" Please try again in {math.ceil(delay)} seconds."
        super().__init__(message)


@dataclass
class GeminiText:
    content: str

    @property
    def text(self):
        return self.content


def _google_client(key):
    from google import genai
    from google.genai import types
    return genai.Client(api_key=key, vertexai=False, http_options=types.HttpOptions(
        timeout=60000, retry_options=types.HttpRetryOptions(attempts=1)))


def _google_request(messages, model, json_mode=False):
    instructions = []
    contents = []
    for role, text in messages:
        if role == "system":
            instructions.append(text)
        else:
            contents.append({"role": "model" if role in ("assistant", "ai") else "user",
                             "parts": [{"text": text}]})
    config = dict(system_instruction="\n".join(instructions) or None, temperature=0,
                  max_output_tokens=2000, automatic_continuation=False,
                  automatic_function_calling={"disable": True})
    if json_mode:
        config["response_mime_type"] = "application/json"
    return dict(model=model, contents=contents, config=config)


def _groq_client(key, model):
    from langchain_groq import ChatGroq
    return ChatGroq(api_key=key, model=model, temperature=0, max_tokens=2000,
                    timeout=60, max_retries=0)


def _retry_after(error):
    headers = getattr(getattr(error, "response", None), "headers", {})
    hint = headers.get("retry-after") or headers.get("Retry-After")
    if hint:
        try:
            seconds = float(hint)
        except ValueError:
            try:
                seconds = parsedate_to_datetime(hint).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError, OSError):
                seconds = 0
        if math.isfinite(seconds) and seconds > 0:
            return seconds
    # Gemini also returns google.rpc.RetryInfo in the structured error.
    details = getattr(error, "details", None) or []
    if isinstance(details, dict):
        details = details.get("error", details).get("details", [])
    for detail in details:
        if isinstance(detail, dict) and "retryDelay" in detail:
            try:
                seconds = float(str(detail["retryDelay"]).removesuffix("s"))
                if math.isfinite(seconds) and seconds > 0:
                    return seconds
            except ValueError:
                pass
    return None


def _usage(response, event):
    usage = getattr(response, "usage_metadata", None)
    if not usage:
        return
    if isinstance(usage, dict):
        values = (usage.get(k) for k in ("input_tokens", "output_tokens", "total_tokens"))
    else:
        values = (getattr(usage, k, None) for k in
                  ("prompt_token_count", "candidates_token_count", "total_token_count"))
    # Streaming metadata can be cumulative. Never add repeated snapshots.
    for key, value in zip(("input_tokens", "output_tokens", "total_tokens"), values):
        if isinstance(value, int):
            event[key] = value


def _gemini_text(response):
    for candidate in getattr(response, "candidates", None) or []:
        reason = getattr(candidate, "finish_reason", None)
        if reason and getattr(reason, "value", reason) not in ("STOP", "FINISH_REASON_UNSPECIFIED"):
            # Safety rejections and incomplete answers are never retried on another model.
            raise ProviderError(422)
    return response.text or ""


class LLMProvider:
    def __init__(self, mode="auto"):
        if mode not in PROVIDERS:
            raise ValueError("Unknown provider")
        self.mode = mode
        self.models = {"groq": os.getenv("GROQ_MODEL") or "openai/gpt-oss-20b",
                       "gemini": os.getenv("GEMINI_MODEL") or "gemini-3.1-flash-lite"}
        self._keys = {name: os.getenv(name.upper() + "_API_KEY") for name in self.models}
        self._blocked = {}
        self._lock = Lock()

    def label(self, mode):
        if mode == "auto":
            return " -> ".join(f"{name}/{model}" for name, model in self.models.items())
        return self.models[mode]

    def _routes(self, operation):
        mode = _selection.get() or self.mode
        failures = []
        for name in (("groq", "gemini") if mode == "auto" else (mode,)):
            if not self._keys[name]:
                continue
            with self._lock:
                until, code, quota = self._blocked.get(name, (0, None, None))
            remaining = until - time.monotonic()
            if remaining > 0:
                failures.append(ProviderError(code, remaining, quota))
                continue
            event = dict(provider=name, model=self.models[name], operation=operation,
                         timeout_seconds=60, retry_count=0,
                         fallback=mode == "auto" and name == "gemini", status="success")
            calls = _observations.get()
            if calls is not None:
                calls.append(event)
            yield name, event, failures
        if failures:
            raise min(failures, key=lambda f: f.delay or 0) from None
        raise ProviderError(401)

    def _failure(self, name, error, event, failures, started=False):
        import httpx
        from groq import APIConnectionError
        code = getattr(error, "status_code", None) or getattr(error, "code", None)
        from groq import APITimeoutError
        transport = isinstance(error, (httpx.TransportError, APIConnectionError, TimeoutError, ConnectionError))
        timed_out = isinstance(error, (httpx.TimeoutException, APITimeoutError, TimeoutError))
        if not isinstance(code, int):
            code = getattr(getattr(error, "response", None), "status_code", None)
        http_status = (code if isinstance(code, int) and 100 <= code <= 599
                       and not transport and not isinstance(error, ProviderError) else None)
        if transport:
            code = 503
        retryable = code in (408, 429, 500, 502, 503, 504)
        category = {401: "authentication", 403: "permission", 408: "timeout",
                    429: "rate_limit", 504: "gateway_timeout"}.get(http_status)
        if timed_out:
            category = "timeout"
        elif transport:
            category = "connection"
        elif isinstance(error, ProviderError):
            category = "invalid_response"
        elif not category and http_status:
            category = "server" if http_status >= 500 else "request"
        event.update(status="error", http_status=http_status, error_category=category or "unknown",
                     retryable=retryable and not started, timed_out=timed_out or code in (408, 504))
        if not retryable:
            raise ProviderError(code) from None
        delay = _retry_after(error) or (30 if code == 429 else 5)
        quota = quota_kind(error) if code == 429 else None
        if quota:
            event.update(status="rate_limit", quota=quota)
        event["retry_after"] = delay
        with self._lock:
            deadline = time.monotonic() + delay
            if deadline > self._blocked.get(name, (0,))[0]:
                self._blocked[name] = (deadline, code, quota)
        failure = ProviderError(code, delay, quota)
        if started:
            raise failure from None
        failures.append(failure)

    def invoke(self, messages, *, json_mode=False):
        for name, event, failures in self._routes("classification" if json_mode else "generation"):
            start = time.perf_counter()
            try:
                model = self.models[name]
                if name == "groq":
                    client = _groq_client(self._keys[name], model)
                    if json_mode:
                        client = client.bind(response_format={"type": "json_object"})
                    response = client.invoke(messages)
                    _usage(response, event)
                    if not response.content:
                        raise ProviderError(422)
                    return response
                with _google_client(self._keys[name]) as client:
                    response = client.models.generate_content(**_google_request(messages, model, json_mode))
                    _usage(response, event)
                    text = _gemini_text(response)
                    if not text:
                        raise ProviderError(422)
                    return GeminiText(text)
            except Exception as error:
                self._failure(name, error, event, failures)
            finally:
                event["seconds"] = time.perf_counter() - start

    async def astream(self, messages, *, config=None):
        for name, event, failures in self._routes("stream"):
            start = time.perf_counter()
            started = False
            try:
                model = self.models[name]
                if name == "groq":
                    client = _groq_client(self._keys[name], model)
                    async with aclosing(client.astream(messages, config=config)) as stream:
                        async for chunk in stream:
                            _usage(chunk, event)
                            if chunk.text:
                                started = True
                                yield chunk
                else:
                    with _google_client(self._keys[name]) as client:
                        async with client.aio as aio:
                            stream = await aio.models.generate_content_stream(**_google_request(messages, model))
                            async with aclosing(stream):
                                async for chunk in stream:
                                    _usage(chunk, event)
                                    text = _gemini_text(chunk)
                                    if text:
                                        started = True
                                        yield GeminiText(text)
                if not started:
                    raise ProviderError(422)
                return
            except Exception as error:
                self._failure(name, error, event, failures, started)
            finally:
                event["seconds"] = time.perf_counter() - start
