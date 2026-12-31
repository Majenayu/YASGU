"""LLM router (plan.md 5.2): Groq -> Gemini -> OpenRouter :free -> Cloudflare Workers AI, order from brains.json.

Request shapes, looked up in the vendors' current API docs (2026-12-31):
- Groq: POST https://api.groq.com/openai/v1/chat/completions, "Authorization: Bearer <GROQ_API_KEY>", OpenAI chat body;
  JSON mode response_format {"type": "json_object"}; reply choices[0].message.content; models GET /openai/v1/models.
- Gemini: POST https://generativelanguage.googleapis.com/v1beta/models/<model>:generateContent, header
  "x-goog-api-key: <GEMINI_API_KEY>"; body {"contents": [{"role", "parts": [{"text"}]}], "systemInstruction",
  "generationConfig": {"temperature", "responseMimeType": "application/json"}}; reply candidates[0].content.parts[].text;
  models GET /v1beta/models.
- OpenRouter: POST https://openrouter.ai/api/v1/chat/completions, "Authorization: Bearer <OPENROUTER_API_KEY>", OpenAI chat
  body, response_format {"type": "json_object"}; models GET /api/v1/models; key limits GET /api/v1/key.
- Cloudflare: POST https://api.cloudflare.com/client/v4/accounts/<CF_ACCOUNT_ID>/ai/run/<model>, "Authorization: Bearer
  <CF_API_TOKEN>", body {"messages": [...]}; reply result.choices[0].message.content (newer models) or result.response.
Model names are never hard-coded: brains.json models.<provider>.<task> or env BRAINS_MODEL_<PROVIDER>_<TASK>.
Keys are read with config.env and never logged or returned.
"""
import json
import re

from pipeline import config
from pipeline.brains import config as bcfg, schemas, state
from pipeline.brains.core import Agent, AgentError, Slot, run_slot

PROFILES = {"creative": 0.8, "strict_json": 0.2, "judge": 0.0}
DEFAULT_ORDER = ("groq", "gemini", "openrouter", "cloudflare")
TIMEOUT = 60


def _post(url, headers, body, timeout=TIMEOUT):
    import requests
    r = requests.post(url, headers=headers, json=body, timeout=timeout)
    return r.status_code, dict(r.headers), r.text


def _get(url, headers, timeout=30):
    import requests
    r = requests.get(url, headers=headers, timeout=timeout)
    return r.status_code, dict(r.headers), r.text


def _raise_for(provider, status, headers, text):
    if status == 429:
        retry = (headers or {}).get("retry-after") or (headers or {}).get("Retry-After")
        state.record_429(provider, retry)
        raise AgentError("unavailable", f"{provider} rate limited (429)", retry_after=retry)
    if status in (401, 403):
        raise AgentError("unavailable", f"{provider} rejected the key ({status})")
    if status in (408, 500, 502, 503, 504):
        raise AgentError("transient", f"{provider} HTTP {status}", retry_after=(headers or {}).get("retry-after"))
    if status >= 400:
        raise AgentError("fatal", f"{provider} HTTP {status}: {str(text)[:160]}")


class Provider:
    name, key_names = "", ()

    def __init__(self, env=config.env, post=_post, get=_get):
        self.env, self.post, self.get = env, post, get

    def keys(self):
        vals = [(self.env(k) or "").strip() for k in self.key_names]
        return vals if all(vals) else None

    def chat(self, model, messages, temperature, json_mode):
        raise NotImplementedError

    def list_models(self):
        raise NotImplementedError


class OpenAICompatible(Provider):
    url = models_url = ""

    def headers(self):
        return {"Authorization": f"Bearer {self.keys()[0]}", "Content-Type": "application/json"}

    def chat(self, model, messages, temperature, json_mode):
        body = {"model": model, "messages": messages, "temperature": temperature}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        status, headers, text = self.post(self.url, self.headers(), body)
        _raise_for(self.name, status, headers, text)
        data = json.loads(text)
        usage = data.get("usage") or {}
        return data["choices"][0]["message"]["content"], {"tokens_in": usage.get("prompt_tokens"), "tokens_out": usage.get("completion_tokens")}

    def list_models(self):
        status, headers, text = self.get(self.models_url, self.headers())
        _raise_for(self.name, status, headers, text)
        return sorted(m["id"] for m in json.loads(text).get("data", []))


class Groq(OpenAICompatible):
    name, key_names = "groq", ("GROQ_API_KEY",)
    url, models_url = "https://api.groq.com/openai/v1/chat/completions", "https://api.groq.com/openai/v1/models"


class OpenRouter(OpenAICompatible):
    name, key_names = "openrouter", ("OPENROUTER_API_KEY",)
    url, models_url = "https://openrouter.ai/api/v1/chat/completions", "https://openrouter.ai/api/v1/models"

    def headers(self):
        return {**super().headers(), "X-OpenRouter-Title": "YASGU", "X-OpenRouter-App-Visibility": "hidden"}

    def free_daily_requests(self):
        status, headers, text = self.get("https://openrouter.ai/api/v1/key", self.headers())
        _raise_for(self.name, status, headers, text)
        return (json.loads(text).get("data") or {}).get("free_model_daily_requests")


class Gemini(Provider):
    name, key_names = "gemini", ("GEMINI_API_KEY",)
    base = "https://generativelanguage.googleapis.com/v1beta"

    def headers(self):
        return {"x-goog-api-key": self.keys()[0], "Content-Type": "application/json"}

    def chat(self, model, messages, temperature, json_mode):
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages if m["role"] != "system"]
        body = {"contents": contents, "generationConfig": {"temperature": temperature}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        status, headers, text = self.post(f"{self.base}/models/{model}:generateContent", self.headers(), body)
        _raise_for(self.name, status, headers, text)
        data = json.loads(text)
        parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
        usage = data.get("usageMetadata") or {}
        return "".join(p.get("text", "") for p in parts), {"tokens_in": usage.get("promptTokenCount"),
                                                            "tokens_out": usage.get("candidatesTokenCount")}

    def list_models(self):
        status, headers, text = self.get(f"{self.base}/models", self.headers())
        _raise_for(self.name, status, headers, text)
        return sorted(m["name"].removeprefix("models/") for m in json.loads(text).get("models", []))


class Cloudflare(Provider):
    name, key_names = "cloudflare", ("CF_ACCOUNT_ID", "CF_API_TOKEN")

    def headers(self):
        return {"Authorization": f"Bearer {self.keys()[1]}", "Content-Type": "application/json"}

    def chat(self, model, messages, temperature, json_mode):
        url = f"https://api.cloudflare.com/client/v4/accounts/{self.keys()[0]}/ai/run/{model}"
        body = {"messages": messages, "temperature": temperature}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        status, headers, text = self.post(url, self.headers(), body)
        _raise_for(self.name, status, headers, text)
        data = json.loads(text)
        if not data.get("success", True):
            raise AgentError("fatal", f"cloudflare error: {str(data.get('errors'))[:160]}")
        res = data.get("result") or {}
        if isinstance(res.get("response"), (dict, list)):
            return json.dumps(res["response"]), {}
        if res.get("choices"):
            return res["choices"][0]["message"]["content"], {}
        return str(res.get("response") or ""), {}

    def list_models(self):
        url = f"https://api.cloudflare.com/client/v4/accounts/{self.keys()[0]}/ai/models/search?task=Text%20Generation"
        status, headers, text = self.get(url, self.headers())
        _raise_for(self.name, status, headers, text)
        return sorted(m.get("name") for m in json.loads(text).get("result", []) if m.get("name"))


PROVIDERS = {"groq": Groq, "gemini": Gemini, "openrouter": OpenRouter, "cloudflare": Cloudflare}


def ask(router, method, *args, **kwargs):
    """Call router.<method>; when every provider failed, report the agent as unavailable instead of stopping the job."""
    from pipeline.brains.core import NeedsAttention
    if router is None:
        raise AgentError("unavailable", "no LLM router")
    try:
        return getattr(router, method)(*args, **kwargs)
    except NeedsAttention as e:
        raise AgentError("unavailable", f"no LLM provider answered ({str(e)[:160]})")


def parse_json(text):
    """JSON object from a model reply: strips ``` fences and text around the outermost object."""
    t = str(text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except ValueError:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    raise AgentError("invalid", "Reply was not valid JSON. Answer with one JSON object only.")


class LLMRouter:
    def __init__(self, cfg=None, env=config.env, post=_post, get=_get, providers=None):
        self.cfg = cfg or bcfg.load()
        self.env = env
        self.providers = providers or {n: cls(env=env, post=post, get=get) for n, cls in PROVIDERS.items()}

    def order(self):
        return list((self.cfg.get("llm") or {}).get("order") or DEFAULT_ORDER)

    def agents(self, task, json_mode, exclude=()):
        out = []
        for name in self.order():
            if name in exclude or name not in self.providers:
                continue
            out.append(Agent(f"llm:{name}", self._fn(name, task, json_mode), provider=name, llm=True))
        return out

    def _fn(self, name, task, json_mode):
        prov = self.providers[name]

        def fn(ctx, messages, feedback):
            if not prov.keys():
                raise AgentError("unavailable", f"{name}: no API key configured")
            model = bcfg.model_for(self.cfg, name, task, env=self.env)
            if not model:
                raise AgentError("unavailable", f"{name}: no model configured for task {task!r}")
            if not state.available(name):
                raise AgentError("unavailable", f"{name}: cooling down after a rate limit")
            msgs = list(messages)
            if feedback:
                msgs.append({"role": "user", "content": f"Your previous answer was rejected: {feedback}. Answer again with a corrected JSON object only."})
            state.record_request(name)
            try:
                text, usage = prov.chat(model, msgs, PROFILES[task], json_mode)
            except AgentError:
                raise
            except (TimeoutError, ConnectionError, OSError) as e:
                raise AgentError("transient", f"{name}: {type(e).__name__}")
            except (ValueError, KeyError, IndexError, TypeError) as e:
                raise AgentError("invalid", f"{name}: malformed reply ({type(e).__name__})")
            return (parse_json(text) if json_mode else text), {"_meta": {"model": model, **usage}}
        return fn

    def complete(self, ctx, brain, slot, task, messages, schema=None, validator=None, exclude=()):
        """Run the providers in order as one slot. Returns parsed JSON (json_mode when schema/validator given)."""
        if task not in PROFILES:
            raise ValueError(f"Unknown task profile {task!r}")
        json_mode = bool(schema or validator)

        def check(obj):
            if schema:
                p = schemas.validate(schema, obj)
                if p:
                    return p
            return validator(obj) if validator else None
        return run_slot(ctx, brain, Slot(slot, self.agents(task, json_mode, exclude), validator=check if json_mode else None), messages)

    def complete_judge(self, ctx, brain, slot, messages, schema=None, validator=None, avoid=None):
        """Judge with a different provider than `avoid` when one is available, else any provider (plan.md 4.1)."""
        from pipeline.brains.core import NeedsAttention
        if avoid:
            try:
                return self.complete(ctx, brain, slot, "judge", messages, schema, validator, exclude=(avoid,))
            except NeedsAttention:
                ctx.flag(f"same_provider_judge:{brain}.{slot}")
        return self.complete(ctx, brain, slot, "judge", messages, schema, validator)

    def winner(self, ctx, brain, slot):
        """Provider that produced the last ok result for brain.slot (used to pick a different judge)."""
        for t in reversed(ctx.trace):
            if t["brain"] == brain and t["slot"] == slot and t["status"] == "ok":
                return t["provider"]
        return None

    def health(self):
        """Names only: which keys exist, and the models each provider lists. Never returns key values."""
        out = {}
        for name, prov in self.providers.items():
            if not prov.keys():
                out[name] = {"key": False, "models": [], "error": None}
                continue
            try:
                out[name] = {"key": True, "models": prov.list_models()[:200], "error": None}
            except Exception as e:  # noqa: BLE001
                out[name] = {"key": True, "models": [], "error": str(getattr(e, "message", e))[:160]}
        return out
