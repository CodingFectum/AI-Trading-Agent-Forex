"""Bounded, structured Ollama transport for historical replay."""
from __future__ import annotations

import json
import math
import socket
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


def post_chat(url, body, timeout):
    request = Request(url, data=json.dumps(body).encode("utf-8"),
                      headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


class OllamaFailure(RuntimeError):
    """No valid response was obtained within the configured attempts."""


class OllamaStructuredClient:
    def __init__(self, model, *, timeout=30, retries=1, base_url="http://127.0.0.1:11434",
                 emit=None, cancelled=None):
        self.model, self.timeout, self.retries = model, timeout, retries
        self.url = base_url.rstrip("/") + "/api/chat"
        self.emit = emit or (lambda kind, payload: None)
        self.cancelled = cancelled or (lambda: False)
        self.schema = None
        self.context = {}

    def with_structured_output(self, schema, method=None):
        self.schema = schema
        return self

    def invoke(self, messages):
        if self.schema is None:
            raise ValueError("A response schema is required")
        body = dict(model=self.model, stream=False, think=False, format=self.schema.model_json_schema(),
                    options=dict(temperature=0, num_predict=1536),
                    messages=[dict(role={"human": "user", "system": "system", "ai": "assistant"}[role],
                                   content=content) for role, content in messages])
        last_error = "cancelled"
        for attempt in range(self.retries + 1):
            if self.cancelled():
                break
            started = time.monotonic()
            self.emit("ai", dict(**self.context, status="requesting", attempt=attempt+1, model=self.model))
            try:
                payload = post_chat(self.url, body, self.timeout)
                content = payload["message"]["content"]
                verdict = self.schema.model_validate_json(content)
                # The legacy schema accepts arbitrary floats. Reject unsafe values
                # before any decision can reach the execution path.
                for name, low, high in (("confidence", 0, 1), ("stop_atr_multiple", 1, 4),
                                        ("take_profit_r", 1, 4)):
                    value = getattr(verdict, name)
                    if not math.isfinite(value) or not low <= value <= high:
                        raise ValueError(f"Invalid {name}")
                self.emit("ai", dict(**self.context, status="validated", attempt=attempt+1, model=self.model,
                    elapsed_seconds=round(time.monotonic()-started, 3), raw_response=content[:12000],
                    input_tokens=payload.get("prompt_eval_count"), output_tokens=payload.get("eval_count")))
                return verdict
            except (URLError, OSError, ValueError, KeyError, TypeError) as exc:
                # Avoid storing request bodies or headers in error logs.
                last_error = type(exc).__name__
                cause = exc.reason if isinstance(exc, URLError) else exc
                failure_kind = "timeout" if isinstance(cause, (TimeoutError, socket.timeout)) else "error"
                self.emit("ai", dict(**self.context, status="error", failure_kind=failure_kind,
                    attempt=attempt+1, model=self.model,
                    elapsed_seconds=round(time.monotonic()-started, 3), error=last_error))
                if attempt < self.retries and not self.cancelled():
                    time.sleep(min(2 ** attempt, 4))
        raise OllamaFailure(f"Ollama response unavailable ({last_error})")
