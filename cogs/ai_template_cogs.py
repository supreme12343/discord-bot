"""
cogs/ai_template_cogs.py — Shared Gemini helper for every AI-powered cog.

This is NOT a cog itself — it's a library other cogs import from. It has a
no-op setup() only so main.py's auto-loader (which tries to load every .py
file in cogs/) doesn't print a false "failed to load" error on startup.

WHY THIS EXISTS
────────────────
The joke cog that got hand-written outside this pattern had the exact bug
ai_chat.py used to have before its own fix: ANY failure — bad payload,
blocked content, wrong response shape, a single dead API key — all got
swallowed into the same generic "my brain is buffering" message. That
makes it impossible to tell what's actually wrong from the bot's behavior
alone; you have to go dig through console logs every single time.

This module fixes that at the source, once, so every new AI cog gets it
for free:
    • Tries every configured Gemini key before giving up (one dead/rate-
      limited key doesn't kill the feature).
    • Raises GeminiError with the REAL status code / body on total
      failure, instead of a canned string — callers can decide what to
      show the user, but at minimum print(exc) gives you the truth.
    • One shared aiohttp session instead of a new one per request.
    • Defensive response parsing — a blocked/empty candidate becomes a
      clear error, not a bare KeyError with no context.

HOW TO USE THIS IN A NEW COG
──────────────────────────────
    from cogs.ai_template_cogs import call_gemini, GeminiError

    @app_commands.command(name="joke")
    async def joke(self, interaction: discord.Interaction):
        await interaction.response.defer()
        try:
            text = await call_gemini(
                "Tell me a short, clever, genuinely funny joke. No intro text.",
                temperature=0.9,
                max_output_tokens=200,
            )
        except GeminiError as exc:
            print(f"[joke] Gemini call failed: {exc}")
            return await interaction.followup.send(
                "Couldn't reach the AI just now — try again in a bit."
            )
        await interaction.followup.send(text)

If your cog needs tool-calling (fetching live server data mid-conversation
like ai_chat.py does), that's a bigger pattern than this file covers —
look at cogs/ai_chat.py's _call_with_tools / _TOOLS for that instead.
This module is for simple one-shot "give me text back" AI features:
jokes, roasts, flavor text, trivia questions, name generators, etc.
"""

import asyncio
import os

import aiohttp

# ── CONFIG ──────────────────────────────────────────────────────────────
DEFAULT_MODEL = "gemini-3.1-flash-lite"
GEMINI_REST_URL = (
    "https://generativelanguage.googleapis.com/v1beta"
    "/models/{model}:generateContent?key={key}"
)

GEMINI_KEYS: list[str] = [
    k
    for k in [
        os.getenv("GEMINI_KEY_1"),
        os.getenv("GEMINI_KEY_2"),
        os.getenv("GEMINI_KEY_3"),
        os.getenv("GEMINI_KEY_4"),
        os.getenv("GEMINI_KEY_5"),
    ]
    if k
]


class GeminiError(Exception):
    """Raised when every configured key failed. str(exc) has the real cause."""

    def __init__(self, message: str, rate_limited: bool = False):
        super().__init__(message)
        self.rate_limited = rate_limited


class _KeyRotator:
    def __init__(self, keys: list[str]):
        self._keys = keys
        self._i = 0
        self._lock = asyncio.Lock()

    async def next_key(self) -> str:
        async with self._lock:
            if not self._keys:
                raise GeminiError(
                    "No Gemini API keys configured — set GEMINI_KEY_1 … GEMINI_KEY_5."
                )
            key = self._keys[self._i % len(self._keys)]
            self._i += 1
            return key

    def __len__(self):
        return len(self._keys)


_rotator = _KeyRotator(GEMINI_KEYS)
_session: aiohttp.ClientSession | None = None


async def _get_session() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession()
    return _session


async def call_gemini(
    prompt: str,
    system_prompt: str | None = None,
    temperature: float = 0.9,
    max_output_tokens: int = 800,
    model: str | None = None,
    json_mode: bool = False,
) -> str:
    """
    One-shot Gemini call, no tool-calling, no conversation history.
    Returns the model's plain text reply. Raises GeminiError (with the
    real underlying cause in the message) if every key fails.
    """
    model = model or DEFAULT_MODEL
    session = await _get_session()

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
        },
    }
    if json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"

    if system_prompt:
        # camelCase is required by the v1beta REST API — snake_case
        # system_instruction is silently rejected and looks identical to
        # a rate-limit failure if you're not printing the real body.
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    last_err = "Unknown error"
    saw_non_429 = False

    for _ in range(max(len(_rotator), 1)):
        key = await _rotator.next_key()
        url = GEMINI_REST_URL.format(model=model, key=key)
        try:
            async with session.post(
                url, json=payload, timeout=aiohttp.ClientTimeout(total=45)
            ) as resp:
                if resp.status == 429:
                    last_err = "HTTP 429 (rate limited)"
                    await asyncio.sleep(0.4)
                    continue
                if resp.status != 200:
                    saw_non_429 = True
                    body = (await resp.text())[:400]
                    last_err = f"HTTP {resp.status}: {body}"
                    continue

                data = await resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    saw_non_429 = True
                    last_err = f"No candidates returned: {str(data)[:400]}"
                    continue

                cand = candidates[0]
                finish_reason = cand.get("finishReason")
                content = cand.get("content")
                if not content or not content.get("parts"):
                    saw_non_429 = True
                    last_err = (
                        f"Empty response (finishReason={finish_reason}) — "
                        f"often means the prompt was blocked by safety filters."
                    )
                    continue

                text = "".join(
                    p.get("text", "") for p in content["parts"] if "text" in p
                ).strip()
                if not text:
                    saw_non_429 = True
                    last_err = f"Response had no text parts: {str(content)[:300]}"
                    continue
                return text

        except asyncio.TimeoutError:
            saw_non_429 = True
            last_err = "Timeout"
            continue
        except Exception as exc:
            saw_non_429 = True
            last_err = f"{type(exc).__name__}: {exc}"
            continue

    raise GeminiError(
        f"All {max(len(_rotator), 1)} key(s) failed — last error: {last_err}",
        rate_limited=not saw_non_429,
    )


async def setup(client):
    # Intentionally not a cog — nothing to register. This just satisfies
    # main.py's auto-loader so it doesn't log a false failure on startup.
    pass
