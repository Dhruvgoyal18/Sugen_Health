"""LLM providers behind one tiny interface, with a hard spend guard.

Design constraints from the brief:
- one US$1 budget across providers for 300 notes; a call that would exceed it is refused upstream,
  so we enforce our own lower ceiling (CODER_BUDGET_USD, default 0.80) and reserve the worst-case
  cost of each call before making it;
- at run time the only reachable hosts are api.openai.com / api.anthropic.com via HTTPS_PROXY,
  which the official SDKs honour from the environment (we never build our own HTTP client);
- any failure must degrade to the retrieval-only answer for that note, never crash the run.
"""
import json
import os
import re
import threading
import time

# USD per 1M tokens (input, output). Unknown models are charged at a deliberately high rate so
# the guard stays conservative. Sources: provider pricing pages, checked 2026-11-22.
PRICES = {
    "gpt-5-mini": (0.25, 2.00),
    "gpt-5-nano": (0.05, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4o-mini": (0.15, 0.60),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
    # Groq (rounded up from groq.com/pricing so the guard stays conservative)
    "openai/gpt-oss-120b": (0.15, 0.75),
    "openai/gpt-oss-20b": (0.10, 0.50),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama-3.1-8b-instant": (0.05, 0.08),
}
UNKNOWN_PRICE = (2.00, 8.00)

OPENAI_PREFS = ["gpt-5-mini", "gpt-4.1-mini", "gpt-5-nano", "gpt-4o-mini"]
ANTHROPIC_PREFS = ["claude-haiku-5-5"]
GROQ_PREFS = ["openai/gpt-oss-120b", "llama-3.3-70b-versatile", "openai/gpt-oss-20b", "llama-3.1-8b-instant"]
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
KEY_VARS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "groq": "GROQ_API_KEY"}


def price(model):
    for k, v in PRICES.items():
        if model == k or model.startswith(k + "-20"):
            return v
    return UNKNOWN_PRICE


class Budget:
    def __init__(self, limit):
        self.limit = limit
        self.spent = 0.0
        self.reserved = 0.0
        self.calls = 0
        self.lock = threading.Lock()

    def reserve(self, usd):
        with self.lock:
            if self.spent + self.reserved + usd > self.limit:
                return False
            self.reserved += usd
            return True

    def settle(self, reserved, actual):
        with self.lock:
            self.reserved -= reserved
            self.spent += actual
            self.calls += 1


class LLMError(Exception):
    pass


def parse_json(text):
    if not text:
        raise LLMError("empty response")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise LLMError("no JSON object in response")
    return json.loads(m.group(0))


class Provider:
    name = "base"

    def __init__(self, budget, log):
        self.budget = budget
        self.log = log
        self.model = None
        self.dead = False
        self.fail_streak = 0
        self.lock = threading.Lock()

    def _record(self, ok):
        with self.lock:
            self.fail_streak = 0 if ok else self.fail_streak + 1
            if self.fail_streak >= 6 and not self.dead:
                self.dead = True
                self.log(f"llm: {self.name} disabled after {self.fail_streak} consecutive failures")

    def json_call(self, system, user, max_out):
        """Returns parsed JSON dict or raises LLMError. Enforces the budget."""
        if self.dead:
            raise LLMError("provider disabled")
        pin, pout = price(self.model)
        est_in = (len(system) + len(user)) / 3.0 + 50  # chars/3 over-estimates tokens on purpose
        worst = (est_in * pin + max_out * pout) / 1e6
        if not self.budget.reserve(worst):
            raise LLMError("budget ceiling reached")
        actual = worst
        try:
            text, tin, tout = self._call(system, user, max_out)
            actual = (tin * pin + tout * pout) / 1e6
            out = parse_json(text)
            self._record(True)
            return out
        except LLMError:
            self._record(False)
            raise
        except Exception as e:
            self._record(False)
            raise LLMError(f"{type(e).__name__}: {str(e)[:200]}")
        finally:
            self.budget.settle(worst, actual)


class OpenAIProvider(Provider):
    name = "openai"
    label = "OpenAI"
    models_env = "CODER_OPENAI_MODELS"
    default_prefs = OPENAI_PREFS
    workers = 8

    def _client(self, openai):
        return openai.OpenAI(max_retries=2, timeout=90.0)

    def _reasoning(self):
        return "minimal" if re.match(r"^(gpt-5|o\d)", self.model) else None

    def __init__(self, budget, log):
        super().__init__(budget, log)
        import openai
        self.openai = openai
        self.client = self._client(openai)
        prefs = [m.strip() for m in os.environ.get(self.models_env, "").split(",") if m.strip()] or self.default_prefs
        self.model = prefs[0]
        try:
            avail = {m.id for m in self.client.models.list()}
            pick = [m for m in prefs if m in avail]
            if pick:
                self.model = pick[0]
            else:
                log(f"llm: none of {prefs} listed by {self.label}; trying {self.model}")
        except Exception as e:
            log(f"llm: could not list {self.label} models ({type(e).__name__}); trying {self.model}")
        self.reasoning = self._reasoning()

    def _call(self, system, user, max_out):
        kw = dict(model=self.model, max_completion_tokens=max_out,
                  messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                  response_format={"type": "json_object"})
        if self.reasoning:
            kw["reasoning_effort"] = self.reasoning
        try:
            r = self.client.chat.completions.create(**kw)
        except self.openai.BadRequestError as e:
            msg = str(e).lower()
            if "reasoning" in msg and self.reasoning:
                # newer models renamed the lowest effort level; step up once, then drop the field
                self.reasoning = "low" if self.reasoning == "minimal" else None
                self.log(f"llm: reasoning_effort rejected, now {self.reasoning}")
            elif "response_format" in msg:
                kw.pop("response_format", None)
            else:
                raise
            kw.pop("reasoning_effort", None)
            if self.reasoning:
                kw["reasoning_effort"] = self.reasoning
            r = self.client.chat.completions.create(**kw)
        u = r.usage
        text = r.choices[0].message.content or ""
        return text, (u.prompt_tokens if u else 0), (u.completion_tokens if u else max_out)


class GroqProvider(OpenAIProvider):
    """Groq serves an OpenAI-compatible API, so this reuses the OpenAI SDK with Groq's base URL.
    Groq's free tier is rate limited (requests and tokens per minute), so it gets more SDK retries
    (which honour Retry-After on 429) and fewer worker threads by default."""
    name = "groq"
    label = "Groq"
    models_env = "CODER_GROQ_MODELS"
    default_prefs = GROQ_PREFS
    workers = 2

    def _client(self, openai):
        return openai.OpenAI(api_key=os.environ["GROQ_API_KEY"],
                             base_url=os.environ.get("GROQ_BASE_URL", GROQ_BASE_URL),
                             max_retries=6, timeout=90.0)

    def _reasoning(self):
        # gpt-oss models accept low/medium/high; Llama models reject the field entirely.
        return "low" if "gpt-oss" in self.model else None


class AnthropicProvider(Provider):
    name = "anthropic"
    workers = 8

    def __init__(self, budget, log):
        super().__init__(budget, log)
        import anthropic
        self.client = anthropic.Anthropic(max_retries=2, timeout=90.0)
        prefs = [m.strip() for m in os.environ.get("CODER_ANTHROPIC_MODELS", "").split(",") if m.strip()] or ANTHROPIC_PREFS
        self.model = prefs[0]

    def _call(self, system, user, max_out):
        r = self.client.messages.create(
            model=self.model, max_tokens=max_out, system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "low"},
        )
        if r.stop_reason == "refusal":
            raise LLMError("refusal")
        text = "".join(b.text for b in r.content if b.type == "text")
        return text, r.usage.input_tokens, r.usage.output_tokens


def make_provider(log):
    """Pick a provider from the keys present. CODER_PROVIDER=groq|openai|anthropic|none overrides."""
    limit = float(os.environ.get("CODER_BUDGET_USD", "0.80"))
    budget = Budget(limit)
    want = os.environ.get("CODER_PROVIDER", "").lower()
    classes = {"openai": OpenAIProvider, "anthropic": AnthropicProvider, "groq": GroqProvider}
    if want in classes:
        order = [want]
    elif want == "none":
        order = []
    else:
        # Groq first when its key is set (it is only set deliberately); then OpenAI, the path
        # evaluated live on the dev set; then Anthropic.
        order = ["groq", "openai", "anthropic"]
    for p in order:
        if not os.environ.get(KEY_VARS[p]):
            if want == p:
                log(f"llm: CODER_PROVIDER={p} but {KEY_VARS[p]} is not set")
            continue
        try:
            prov = classes[p](budget, log)
            log(f"llm: using {p} model {prov.model}, budget ceiling ${limit:.2f}")
            return prov, budget
        except Exception as e:
            log(f"llm: {p} unavailable ({type(e).__name__}: {e})")
    log("llm: no provider, retrieval-only mode")
    return None, budget
