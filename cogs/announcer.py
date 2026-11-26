
import asyncio
import json
import os
from collections import defaultdict
from datetime import datetime, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

# ── CONSTANTS FROM AI_CHAT.PY ──────────────────────────────────────────────────
SUPERUSER_IDS = [823861966664892417, 1072509046235598929]
MODEL = "gemini-3.1-flash-lite"
MAX_OUTPUT_TOKENS = 2048
MAX_TOOL_ROUNDS = 6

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

# ── SYSTEM PROMPT ──────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """\
You are an AI assistant specialized in creating engaging and informative Discord announcement panels.
Your task is to take a given topic and generate a compelling announcement panel using the `send_panel` tool.
The panel should have a clear title, a detailed description, and optionally, relevant fields and a footer.
Aim for a professional, enthusiastic, and clear tone. Use markdown for formatting where appropriate.
Always use the `send_panel` tool to deliver the announcement. Do NOT reply with plain text.
"""

# ── TOOL DEFINITIONS ───────────────────────────────────────────────────────────
_TOOLS = [
    {
        "functionDeclarations": [
            {
                "name": "send_panel",
                "description": (
                    "Send a rich, polished Discord embed card directly to the channel — "
                    "a title, a description, optional name/value fields, and an optional "
                    "footer. Use this to make an announcement pop."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "title": {
                            "type": "STRING",
                            "description": "Short, punchy panel title.",
                        },
                        "description": {
                            "type": "STRING",
                            "description": "Main body text. Markdown supported.",
                        },
                        "color": {
                            "type": "STRING",
                            "description": (
                                "Optional hex color like '#5865F2' or '#43B581'. "
                                "Defaults to blurple if omitted."
                            ),
                        },
                        "fields": {
                            "type": "ARRAY",
                            "description": (
                                "Optional list of name/value fields for structured data."
                            ),
                            "items": {
                                "type": "OBJECT",
                                "properties": {
                                    "name": {"type": "STRING"},
                                    "value": {"type": "STRING"},
                                    "inline": {"type": "BOOLEAN"},
                                },
                                "required": ["name", "value"],
                            },
                        },
                        "footer": {
                            "type": "STRING",
                            "description": "Optional small footer line.",
                        },
                    },
                    "required": ["title", "description"],
                },
            },
        ]
    }
]

# ── API KEY ROTATOR ────────────────────────────────────────────────────────────
class _KeyRotator:
    def __init__(self, keys: list[str]):
        self._keys = keys
        self._index = 0
        self._lock = asyncio.Lock()

    async def next_key(self) -> str:
        async with self._lock:
            if not self._keys:
                raise RuntimeError(
                    "No Gemini API keys configured — set GEMINI_KEY_1 … GEMINI_KEY_5."
                )
            key = self._keys[self._index % len(self._keys)]
            self._index += 1
            return key

    def __len__(self) -> int:
        return len(self._keys)

# ── GEMINI REST — WITH TOOL CALL LOOP ──────────────────────────────────────────
class _GeminiError(Exception):
    def __init__(self, message: str, rate_limited: bool = False):
        super().__init__(message)
        self.rate_limited = rate_limited

async def _api_request(
    session: aiohttp.ClientSession,
    rotator: _KeyRotator,
    contents: list[dict],
    tools: list[dict],
) -> list[dict]:
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "tools": tools,
        "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
        "generationConfig": {
            "maxOutputTokens": MAX_OUTPUT_TOKENS,
            "temperature": 0.7,
        },
    }

    last_err = "Unknown error"
    saw_non_429 = False

    for _ in range(max(len(rotator), 1)):
        key = await rotator.next_key()
        url = GEMINI_REST_URL.format(model=MODEL, key=key)
        try:
            async with session.post(
                url,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=45),
            ) as resp:
                if resp.status == 429:
                    last_err = "HTTP 429 (rate limited)"
                    await asyncio.sleep(0.4)
                    continue
                if resp.status in (500, 503):
                    saw_non_429 = True
                    last_err = f"HTTP {resp.status} (upstream error)"
                    await asyncio.sleep(0.4)
                    continue
                if resp.status != 200:
                    saw_non_429 = True
                    body = (await resp.text())[:300]
                    last_err = f"HTTP {resp.status}: {body}"
                    continue
                data = await resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    saw_non_429 = True
                    last_err = f"No candidates in response: {json.dumps(data)[:300]}"
                    continue
                return candidates[0]["content"]["parts"]
        except asyncio.TimeoutError:
            saw_non_429 = True
            last_err = "Timeout"
            continue
        except Exception as exc:
            saw_non_429 = True
            last_err = f"{type(exc).__name__}: {exc}"
            continue

    raise _GeminiError(
        f"All {max(len(rotator), 1)} key(s) failed — last error: {last_err}",
        rate_limited=not saw_non_429,
    )

async def _call_with_tools(
    session: aiohttp.ClientSession,
    rotator: _KeyRotator,
    contents: list[dict],
    tool_executor,  # async callable(name, args) -> str
) -> str:
    current = list(contents)

    for _ in range(MAX_TOOL_ROUNDS):
        parts = await _api_request(session, rotator, current, _TOOLS)

        fn_calls = [p for p in parts if "functionCall" in p]
        if not fn_calls:
            return "".join(p.get("text", "") for p in parts if "text" in p)

        current.append({"role": "model", "parts": parts})

        fn_responses = []
        for part in fn_calls:
            fn_name = part["functionCall"]["name"]
            fn_args = part["functionCall"].get("args", {})
            result = await tool_executor(fn_name, fn_args)
            fn_responses.append(
                {
                    "functionResponse": {
                        "name": fn_name,
                        "response": {"result": result},
                    }
                }
            )

        current.append({"role": "user", "parts": fn_responses})

    return "*(Reached the maximum number of tool calls — please try again.)*"

# ── TOOL IMPLEMENTATIONS ───────────────────────────────────────────────────────
async def _tool_send_panel(
    channel: discord.abc.Messageable,
    title: str,
    description: str,
    color: str | None = None,
    fields: list | None = None,
    footer: str | None = None,
) -> str:
    try:
        col = discord.Color.blurple()
        if color:
            try:
                col = discord.Color(int(str(color).lstrip("#"), 16))
            except (ValueError, TypeError):
                pass

        embed = discord.Embed(
            title=str(title)[:256],
            description=str(description)[:4096],
            color=col,
        )
        for f in (fields or [])[:25]:
            if not isinstance(f, dict):
                continue
            name = str(f.get("name", "")).strip()[:256]
            value = str(f.get("value", "")).strip()[:1024]
            if not name or not value:
                continue
            embed.add_field(name=name, value=value, inline=bool(f.get("inline", False)))

        if footer:
            embed.set_footer(text=str(footer)[:2048])

        await channel.send(embed=embed)
        return "Panel sent successfully to the channel."
    except Exception as exc:
        return f"Failed to send panel: {exc}"

# ── COG ────────────────────────────────────────────────────────────────────────
class Announcer(commands.Cog):
    def __init__(self, client: commands.Bot):
        self.client = client
        self._rotator = _KeyRotator(GEMINI_KEYS)
        self._session: aiohttp.ClientSession | None = None

    async def cog_load(self):
        self._session = aiohttp.ClientSession()

    async def cog_unload(self):
        if self._session and not self._session.closed:
            await self._session.close()

    @property
    def _sess(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def _execute_tool(
        self,
        name: str,
        args: dict,
        channel: discord.abc.Messageable,
    ) -> str:
        try:
            if name == "send_panel":
                return await _tool_send_panel(
                    channel,
                    title=args.get("title", ""),
                    description=args.get("description", ""),
                    color=args.get("color"),
                    fields=args.get("fields"),
                    footer=args.get("footer"),
                )
            return f"Unknown tool: {name}"
        except Exception as exc:
            return f"Tool error: {exc}"

    @app_commands.command(name="announce", description="Create and send an announcement panel.")
    @app_commands.describe(topic="The topic of the announcement.")
    async def announce(self, interaction: discord.Interaction, topic: str):
        if interaction.user.id not in SUPERUSER_IDS and not (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.administrator
        ):
            await interaction.response.send_message(
                "You must be an admin to use this command.", ephemeral=True
            )
            return

        await interaction.response.defer()

        contents = [
            {"role": "user", "parts": [{"text": f"Create an announcement panel about: {topic}"}]}
        ]

        async def tool_exec(name: str, args: dict) -> str:
            return await self._execute_tool(name, args, interaction.channel)

        try:
            response_text = await _call_with_tools(
                self._sess, self._rotator, contents, tool_exec
            )
            if response_text:
                await interaction.followup.send(response_text)
        except _GeminiError as e:
            await interaction.followup.send(
                f"AI Error: {e.message} (rate limited: {e.rate_limited})"
            )
        except Exception as e:
            await interaction.followup.send(f"An unexpected error occurred: {e}")

async def setup(client: commands.Bot):
    await client.add_cog(Announcer(client))
