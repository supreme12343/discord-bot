#!/usr/bin/env python3
"""Interactive Discord channel console.

Run:
    python d.py

Required environment variable:
    DISCORD_TOKEN

Install:
    pip install -U discord.py prompt_toolkit

The token is read from the environment and is never printed or saved.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime

import discord

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import Completer, Completion
    from prompt_toolkit.history import InMemoryHistory
    from prompt_toolkit.patch_stdout import patch_stdout
    from prompt_toolkit.styles import Style
except ImportError as exc:
    raise SystemExit(
        "Missing dependency: prompt_toolkit\n"
        "Run: pip install -U discord.py prompt_toolkit"
    ) from exc


@dataclass
class ChannelChoice:
    number: int
    channel: discord.abc.GuildChannel
    can_read: bool
    can_send: bool


class TerminalCompleter(Completer):
    """Prompt-toolkit completion for commands, channels and @mentions."""

    def __init__(self, console: "TerminalChannelConsole") -> None:
        self.console = console

    def get_completions(self, document, complete_event):
        before = document.text_before_cursor
        line = before.lstrip()
        word = document.get_word_before_cursor(WORD=True)
        start = -len(word)

        if line.startswith(":"):
            parts = line.split()
            command = parts[0].lower() if parts else ""

            commands = [
                ":help",
                ":list",
                ":reload",
                ":to",
                ":select",
                ":channel",
                ":all",
                ":broadcast",
                ":send",
                ":suggest",
                ":people",
                ":pick",
                ":current",
                ":status",
                ":history",
                ":reply",
                ":edit",
                ":delete",
                ":pin",
                ":unpin",
                ":mentions",
                ":clear",
                ":quit",
            ]

            target_commands = {
                ":to",
                ":select",
                ":channel",
                ":suggest",
            }

            if len(parts) <= 1 and not line.endswith(" "):
                for item in commands:
                    if item.startswith(word.lower()):
                        yield Completion(item, start_position=start, display=item)
                return

            if command in target_commands:
                for item in self.console._suggest_channels(word):
                    yield Completion(
                        item,
                        start_position=start,
                        display=item,
                        display_meta="channel",
                    )
                return

        if word.startswith("@") or "@" in word:
            at_index = word.rfind("@")
            mention_prefix = word[at_index:]
            for item in self.console._suggest_mentions(mention_prefix):
                replacement = item
                yield Completion(
                    replacement,
                    start_position=start + at_index,
                    display=replacement,
                    display_meta="mention",
                )


class TerminalChannelConsole(discord.Client):
    def __init__(self, *, show_all: bool = False):
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.messages = True
        intents.message_content = True

        super().__init__(intents=intents)

        self.show_all = show_all
        self.choices: list[ChannelChoice] = []
        self.selected: discord.abc.Messageable | None = None
        self.selected_label = ""
        self.broadcast_all = False
        self.mentions_enabled = True

        self._console_task: asyncio.Task | None = None
        self._started_at = datetime.now()
        self._history = InMemoryHistory()
        self._prompt_session: PromptSession[str] | None = None

    async def setup_hook(self) -> None:
        self._console_task = asyncio.create_task(self._console_loop())

    async def on_ready(self) -> None:
        print(
            f"\nConnected as {self.user} | {len(self.guilds)} server(s) visible.",
            flush=True,
        )

    def _output(self, message: str = "") -> None:
        """Single output path so prompt_toolkit can repaint the prompt safely."""
        print(message, flush=True)

    async def on_message(self, message: discord.Message) -> None:
        # Do not leak private channels into the public server console unless they
        # are actually the selected target.
        if self.broadcast_all:
            watched = {choice.channel.id for choice in self._readable_choices()}
            if message.channel.id not in watched:
                return
        elif message.channel.id != getattr(self.selected, "id", None):
            return

        guild = getattr(message, "guild", None)
        guild_name = getattr(guild, "name", "Direct Messages")
        channel_name = getattr(message.channel, "name", "DM")
        author_name = getattr(
            message.author,
            "display_name",
            getattr(message.author, "name", "Unknown"),
        )

        content = message.content or ""
        if message.attachments:
            attachments = " ".join(attachment.url for attachment in message.attachments)
            content = f"{content} {attachments}".strip()

        timestamp = datetime.now().strftime("%H:%M:%S")
        self._output(
            f"[{timestamp}] [{guild_name} / #{channel_name}] {author_name}: {content}"
        )

    @staticmethod
    def _channel_type(channel: discord.abc.GuildChannel) -> str:
        channel_type = getattr(channel, "type", None)
        return getattr(channel_type, "name", type(channel).__name__.lower())

    @staticmethod
    def _is_messageable(channel: discord.abc.GuildChannel) -> bool:
        return isinstance(channel, discord.abc.Messageable)

    @staticmethod
    def _choice_label(choice: ChannelChoice) -> str:
        return f"{choice.channel.guild.name} / #{choice.channel.name}"

    def _readable_choices(self) -> list[ChannelChoice]:
        return [choice for choice in self.choices if choice.can_read]

    def _sendable_choices(self) -> list[ChannelChoice]:
        return [choice for choice in self.choices if choice.can_send]

    def _selected_guilds_for_members(self) -> list[discord.Guild]:
        if self.broadcast_all:
            return list(self.guilds)

        guild = getattr(self.selected, "guild", None)
        return [guild] if isinstance(guild, discord.Guild) else []

    def _channel_completion_names(self) -> list[str]:
        names = ["ALL"]
        seen = {"all"}

        for choice in self._readable_choices():
            name = choice.channel.name
            key = name.lower()
            if key not in seen:
                names.append(name)
                seen.add(key)

            guild_name = choice.channel.guild.name
            qualified = f"{guild_name}/{name}"
            if qualified.lower() not in seen:
                names.append(qualified)
                seen.add(qualified.lower())

        return names

    def _known_members(
        self,
        guilds: list[discord.Guild] | None = None,
    ) -> list[discord.abc.User]:
        target_guilds = (
            guilds if guilds is not None else self._selected_guilds_for_members()
        )
        members: dict[int, discord.abc.User] = {}

        # Name-based mentions must be resolved inside the target guild.
        # Otherwise a cached user from another server could be expanded into
        # a mention that does not refer to a member of the target server.
        if not target_guilds:
            for user in self.users:
                members[user.id] = user

        for guild in target_guilds:
            for member in guild.members:
                members[member.id] = member
            if guild.me is not None:
                members[guild.me.id] = guild.me

        return list(members.values())

    @staticmethod
    def _member_aliases(member: discord.abc.User) -> set[str]:
        values = {
            getattr(member, "display_name", ""),
            getattr(member, "name", ""),
            getattr(member, "global_name", "") or "",
        }
        return {value for value in values if value}

    @staticmethod
    def _format_mention_alias(alias: str) -> str:
        # Braces allow names containing spaces:
        #     @{John Smith}
        if re.search(r"\s", alias):
            return f"@{{{alias}}}"
        return f"@{alias}"

    def _mention_completion_names(self) -> list[str]:
        names = ["@all", "@everyone", "@here"]
        seen = {name.casefold() for name in names}

        for member in sorted(
            self._known_members(),
            key=lambda item: (
                getattr(item, "display_name", getattr(item, "name", "")).casefold()
            ),
        ):
            for alias in self._member_aliases(member):
                mention = self._format_mention_alias(alias)
                key = mention.casefold()
                if key not in seen:
                    names.append(mention)
                    seen.add(key)

        return names

    def _suggest_mentions(self, prefix: str = "") -> list[str]:
        cleaned = prefix.strip()
        if not cleaned.startswith("@"):
            cleaned = f"@{cleaned}"
        cleaned = cleaned[1:].lstrip("{").casefold()

        return [
            name
            for name in self._mention_completion_names()
            if not cleaned or name[1:].lstrip("{").casefold().startswith(cleaned)
        ]

    def _resolve_member(
        self,
        name: str,
        guilds: list[discord.Guild] | None = None,
    ) -> list[discord.abc.User]:
        lowered = name.casefold()
        matches: dict[int, discord.abc.User] = {}

        for member in self._known_members(guilds):
            if any(
                alias.casefold() == lowered for alias in self._member_aliases(member)
            ):
                matches[member.id] = member

        return list(matches.values())

    @staticmethod
    def _clean_mention_name(name: str) -> str:
        return name.strip().strip("{}").strip().rstrip(".,!?;:")

    def _expand_mentions(
        self,
        content: str,
        *,
        guilds: list[discord.Guild] | None = None,
    ) -> tuple[str, list[str]]:
        if not self.mentions_enabled:
            return content, []

        unresolved: list[str] = []

        # Supports:
        #   @kps
        #   @{John Smith}
        #   @all -> @everyone
        #   @here / @everyone unchanged
        #   @123456789 -> <@123456789>
        pattern = re.compile(r"(?<!\S)@(\{[^{}\n]+\}|[^\s@]+)")

        def replace(match: re.Match[str]) -> str:
            raw_name = match.group(1)
            name = self._clean_mention_name(raw_name)
            lowered = name.casefold()

            if lowered == "all":
                return "@everyone"
            if lowered in {"everyone", "here"}:
                return match.group(0)
            if name.isdigit():
                return f"<@{name}>"

            matches = self._resolve_member(name, guilds)
            if len(matches) == 1:
                return matches[0].mention

            unresolved.append(f"@{name}" + (" (ambiguous)" if len(matches) > 1 else ""))
            return match.group(0)

        return pattern.sub(replace, content), unresolved

    @staticmethod
    def _message_chunks(content: str, limit: int = 2000) -> list[str]:
        """Split messages without needlessly breaking words."""
        if len(content) <= limit:
            return [content]

        chunks: list[str] = []
        remaining = content

        while len(remaining) > limit:
            split_at = remaining.rfind(" ", 0, limit + 1)
            if split_at < max(1, limit // 2):
                split_at = limit

            chunks.append(remaining[:split_at].rstrip())
            remaining = remaining[split_at:].lstrip()

        if remaining:
            chunks.append(remaining)

        return chunks

    def _prompt(self) -> str:
        target = self.selected_label or "none"
        mode = "PING" if self.mentions_enabled else "NO-PING"
        return f"\n[{target} | {mode}] > "

    def _bottom_toolbar(self):
        if self.broadcast_all:
            target = f"ALL • {len(self._sendable_choices())} writable"
        else:
            target = self.selected_label or "no channel selected"

        return [
            ("", f"  {target}   "),
            ("class:toolbar", "Tab: complete"),
            ("", "  "),
            ("class:toolbar", "@name: mention"),
            ("", "  "),
            ("class:toolbar", ":help"),
        ]

    def _print_status(self) -> None:
        if self.broadcast_all:
            target = f"ALL ({len(self._sendable_choices())} writable channels)"
        else:
            target = self.selected_label or "none"

        uptime = datetime.now() - self._started_at
        self._output(
            "\n" + "─" * 78 + "\n"
            f"  PCM Discord Terminal | connected as {self.user}\n"
            f"  Target: {target}\n"
            f"  Mentions: {'enabled' if self.mentions_enabled else 'disabled'}\n"
            f"  Uptime: {str(uptime).split('.')[0]}\n"
            "  Tip: :to <channel-prefix> then Tab, Enter\n"
            "─" * 78
        )

    def _permissions_for(
        self,
        channel: discord.abc.GuildChannel,
    ) -> discord.Permissions | None:
        guild = getattr(channel, "guild", None)
        member = getattr(guild, "me", None)

        if member is None and guild is not None and self.user is not None:
            member = guild.get_member(self.user.id)

        if member is None or not hasattr(channel, "permissions_for"):
            return None

        try:
            return channel.permissions_for(member)
        except (AttributeError, TypeError):
            return None

    async def refresh_channels(self) -> None:
        self.choices = []
        number = 1

        self._output("\n" + "═" * 78)
        self._output("  CHANNELS | type a name with :to, then press Tab")
        self._output("  ALL     | broadcast to every writable channel")
        self._output("═" * 78)

        guilds = list(self.guilds)
        self._output(f"Discord guilds visible in the gateway cache: {len(guilds)}")

        if not guilds:
            self._output(
                "Gateway cache has no guilds; requesting the guild list from Discord..."
            )
            try:
                guilds = await asyncio.wait_for(
                    self._fetch_guilds_from_api(),
                    timeout=15,
                )
            except asyncio.TimeoutError:
                self._output("  ! Guild-list request timed out.")
            except (discord.DiscordException, OSError) as error:
                self._output(f"  ! Guild-list request failed: {error}")

        if not guilds:
            self._output(
                "  No guilds were returned. Confirm this bot account is a member "
                "of a Discord server."
            )
            return

        current_guild_name = ""

        for guild in sorted(guilds, key=lambda item: item.name.casefold()):
            self._output(f"\n  {guild.name} | {len(guild.members)} cached member(s)")

            try:
                channels = list(
                    await asyncio.wait_for(
                        guild.fetch_channels(),
                        timeout=15,
                    )
                )
                self._output(f"    Discord returned {len(channels)} channels.")
            except asyncio.TimeoutError:
                channels = list(getattr(guild, "channels", []))
                self._output(
                    f"  ! {guild.name}: channel request timed out; "
                    f"showing {len(channels)} cached channels"
                )
            except discord.DiscordException as error:
                channels = list(getattr(guild, "channels", []))
                self._output(
                    f"  ! {guild.name}: direct fetch failed ({error}); "
                    f"showing {len(channels)} cached channels"
                )

            # Include threads currently known to the gateway without duplicates.
            known_ids = {channel.id for channel in channels}
            channels.extend(
                thread for thread in guild.threads if thread.id not in known_ids
            )

            channels.sort(
                key=lambda item: (
                    getattr(item, "position", 0),
                    getattr(getattr(item, "parent", None), "position", -1),
                    item.name.casefold(),
                )
            )

            for channel in channels:
                messageable = self._is_messageable(channel)
                permissions = self._permissions_for(channel)

                can_read = bool(
                    messageable
                    and permissions
                    and permissions.view_channel
                    and permissions.read_message_history
                )

                can_send = bool(
                    messageable and permissions and permissions.send_messages
                )

                if not self.show_all and not can_read:
                    continue

                if guild.name != current_guild_name:
                    current_guild_name = guild.name

                marker = (
                    "SEND"
                    if can_send
                    else "read-only"
                    if can_read
                    else "permissions-unknown"
                    if messageable and permissions is None
                    else "not-messageable"
                    if not messageable
                    else "no-read"
                )

                self._output(
                    f"    {number:>3}. #{channel.name:<32} "
                    f"[{self._channel_type(channel):<12} {marker:<19}] "
                    f"id={channel.id}"
                )

                self.choices.append(ChannelChoice(number, channel, can_read, can_send))
                number += 1

        if not self.choices:
            if self.show_all:
                self._output("  No Discord channels were found.")
            else:
                self._output("  No readable message channels were found.")

        self._output(
            f"\n  {len(self._readable_choices())} readable message channels, "
            f"{len(self._sendable_choices())} writable."
        )

    async def _fetch_guilds_from_api(self) -> list[discord.Guild]:
        return [guild async for guild in self.fetch_guilds(limit=None)]

    async def pick_channel(self) -> None:
        """Use an arrow-key picker when stdin is a real terminal."""
        pickable = [choice for choice in self.choices if choice.can_read]

        if not pickable:
            self._output("No channels are available to select.")
            return

        if not sys.stdin.isatty():
            self._output(
                "Arrow selection needs an interactive terminal; "
                "use :select <number|id>."
            )
            return

        self._output(
            "\nArrow picker is not enabled in prompt mode. "
            "Use :select <number|id> or Tab completion."
        )

    def choose_channel(self, value: str) -> str:
        value = value.strip().lstrip("@")

        if value.casefold() in {"all", "*"}:
            self.selected = None
            self.broadcast_all = True
            self.selected_label = "ALL channels"
            return (
                f"Selected ALL: messages will broadcast to "
                f"{len(self._sendable_choices())} writable channels."
            )

        selected: ChannelChoice | None = None
        matches: list[ChannelChoice] = []

        if value.isdigit():
            number = int(value)
            selected = next(
                (choice for choice in self.choices if choice.number == number),
                None,
            )
            if selected is None:
                selected = next(
                    (
                        choice
                        for choice in self.choices
                        if str(choice.channel.id) == value
                    ),
                    None,
                )
        else:
            lowered = value.casefold().lstrip("#")

            if "/" in lowered:
                guild_name, channel_name = lowered.split("/", 1)
                matches = [
                    choice
                    for choice in self.choices
                    if choice.channel.guild.name.casefold() == guild_name
                    and choice.channel.name.casefold().lstrip("#") == channel_name
                ]
            else:
                matches = [
                    choice
                    for choice in self.choices
                    if choice.channel.name.casefold() == lowered
                ]

            if len(matches) == 1:
                selected = matches[0]
            elif len(matches) > 1:
                return (
                    "That name exists in multiple servers. Use :to <server>/<channel>."
                )

            if selected is None and not matches:
                prefix_matches = [
                    choice
                    for choice in self._readable_choices()
                    if choice.channel.name.casefold().startswith(lowered)
                ]

                if len(prefix_matches) == 1:
                    selected = prefix_matches[0]
                elif len(prefix_matches) > 1:
                    suggestions = ", ".join(
                        f"#{choice.channel.name}" for choice in prefix_matches[:8]
                    )
                    return f"Suggestions: {suggestions}. Press Tab to complete."

        if selected is None:
            return (
                "Channel not found. Try :to <partial-name> and press Tab, or use :list."
            )

        if not self._is_messageable(selected.channel):
            return (
                f"{selected.channel.name} is a "
                f"{self._channel_type(selected.channel)} channel and "
                "cannot receive terminal messages."
            )

        if not selected.can_read:
            return "The bot cannot read that channel."

        self.selected = selected.channel
        self.broadcast_all = False
        self.selected_label = self._choice_label(selected)

        send_note = "send enabled" if selected.can_send else "read-only"
        return f"Selected {self.selected_label} ({send_note})."

    @staticmethod
    def _allowed_mentions(enabled: bool) -> discord.AllowedMentions:
        if not enabled:
            return discord.AllowedMentions.none()

        return discord.AllowedMentions(
            everyone=True,
            users=True,
            roles=False,
            replied_user=False,
        )

    async def _send_chunks(
        self,
        channel: discord.abc.Messageable,
        content: str,
        *,
        guilds_for_resolution: list[discord.Guild] | None = None,
    ) -> int:
        expanded, unresolved = self._expand_mentions(
            content,
            guilds=guilds_for_resolution,
        )

        if unresolved:
            self._output(
                "Could not resolve " + ", ".join(unresolved) + "; sent as plain text."
            )

        chunks = self._message_chunks(expanded)
        allowed_mentions = self._allowed_mentions(self.mentions_enabled)

        sent_count = 0
        for chunk in chunks:
            await channel.send(
                chunk,
                allowed_mentions=allowed_mentions,
            )
            sent_count += 1

        return sent_count

    async def send_to_selected(self, content: str) -> None:
        if self.broadcast_all:
            await self.broadcast_message(content)
            return

        if self.selected is None:
            self._output("Select a channel first with :select <number-or-id>.")
            return

        if not content.strip():
            return

        channel = self.selected
        permissions = self._permissions_for(channel)

        if permissions is not None and not permissions.send_messages:
            self._output(
                "The bot has read access but cannot send messages in this channel."
            )
            return

        guild = getattr(channel, "guild", None)

        try:
            count = await self._send_chunks(
                channel,
                content,
                guilds_for_resolution=[guild]
                if isinstance(guild, discord.Guild)
                else None,
            )
            self._output(
                f"Sent to {self.selected_label}"
                f"{f' ({count} chunks)' if count > 1 else ''}."
            )
        except (discord.Forbidden, discord.HTTPException) as error:
            self._output(f"Discord rejected the message: {error}")

    async def broadcast_message(self, content: str) -> None:
        if not content.strip():
            return

        targets = self._sendable_choices()
        if not targets:
            self._output("There are no writable channels available for broadcast.")
            return

        sent = 0
        failures: list[str] = []

        # Resolve @names separately for each server. A member in server A is
        # not necessarily a member of server B, so a single global expansion
        # would produce misleading pings.
        for choice in targets:
            guild = choice.channel.guild
            try:
                count = await self._send_chunks(
                    choice.channel,
                    content,
                    guilds_for_resolution=[guild],
                )
                sent += 1
                if count > 1:
                    self._output(
                        f"  Broadcast -> #{choice.channel.name}: {count} chunks"
                    )
            except (discord.Forbidden, discord.HTTPException) as error:
                failures.append(f"{choice.channel.name}: {error}")

        self._output(f"Broadcast sent to {sent}/{len(targets)} writable channels.")

        if failures:
            self._output("Broadcast failures:")
            for failure in failures:
                self._output(f"  - {failure}")

    def _suggest_channels(self, prefix: str = "") -> list[str]:
        cleaned = prefix.strip().lstrip("#").casefold()

        return [
            name
            for name in self._channel_completion_names()
            if not cleaned or name.casefold().startswith(cleaned)
        ]

    def _print_suggestions(self, prefix: str = "") -> None:
        matches = self._suggest_channels(prefix)

        if not matches:
            self._output("No matching readable channels.")
            return

        self._output("Channel suggestions:")
        for match in matches[:30]:
            self._output(f"  {match}")

    def _print_people(self, prefix: str = "") -> None:
        matches = self._suggest_mentions(prefix)

        if not matches:
            self._output("No known members match that name.")
            return

        self._output("Known mention suggestions:")
        for match in matches[:50]:
            self._output(f"  {match}")

    def _is_exact_channel_name(self, value: str) -> bool:
        cleaned = value.strip().lstrip("@#").casefold()

        return any(
            choice.channel.name.casefold() == cleaned
            or f"{choice.channel.guild.name}/{choice.channel.name}".casefold()
            == cleaned
            for choice in self._readable_choices()
        )

    async def _fetch_message(
        self,
        message_id: str,
    ) -> discord.Message | None:
        if self.selected is None or self.broadcast_all:
            self._output("Select one channel first.")
            return None

        if not message_id.isdigit():
            self._output("Message ID must be a number.")
            return None

        try:
            return await self.selected.fetch_message(int(message_id))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as error:
            self._output(f"Could not fetch that message: {error}")
            return None

    async def print_history(self, count_text: str = "20") -> None:
        if self.selected is None or self.broadcast_all:
            self._output("Select one channel first with :select or :to.")
            return

        try:
            count = max(1, min(int(count_text), 100))
        except ValueError:
            self._output("Usage: :history [1-100]")
            return

        try:
            messages = []
            async for message in self.selected.history(limit=count, oldest_first=False):
                messages.append(message)
        except (discord.Forbidden, discord.HTTPException) as error:
            self._output(f"Could not read history: {error}")
            return

        self._output(f"\nRecent messages in {self.selected_label}:")
        for message in reversed(messages):
            timestamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S")
            author = getattr(
                message.author,
                "display_name",
                getattr(message.author, "name", "Unknown"),
            )
            body = message.content or "[no text]"
            if message.attachments:
                body += " " + " ".join(a.url for a in message.attachments)

            self._output(f"  [{timestamp}] {author} (id={message.id}): {body}")

    async def reply_to_message(self, args: str) -> None:
        parts = args.split(maxsplit=1)
        if len(parts) < 2:
            self._output("Usage: :reply <message-id> <message>")
            return

        message = await self._fetch_message(parts[0])
        if message is None:
            return

        guild = getattr(message.channel, "guild", None)

        expanded, unresolved = self._expand_mentions(
            parts[1],
            guilds=[guild] if isinstance(guild, discord.Guild) else None,
        )
        if unresolved:
            self._output(
                "Could not resolve "
                + ", ".join(unresolved)
                + "; unresolved names remain plain text."
            )

        try:
            sent = await message.reply(
                expanded,
                allowed_mentions=self._allowed_mentions(self.mentions_enabled),
            )
            self._output(f"Reply sent. id={sent.id}")
        except (discord.Forbidden, discord.HTTPException) as error:
            self._output(f"Reply failed: {error}")

    async def edit_message(self, args: str) -> None:
        parts = args.split(maxsplit=1)
        if len(parts) < 2:
            self._output("Usage: :edit <message-id> <new-message>")
            return

        message = await self._fetch_message(parts[0])
        if message is None:
            return

        guild = getattr(message.channel, "guild", None)
        expanded, unresolved = self._expand_mentions(
            parts[1],
            guilds=[guild] if isinstance(guild, discord.Guild) else None,
        )

        if unresolved:
            self._output(
                "Could not resolve "
                + ", ".join(unresolved)
                + "; unresolved names remain plain text."
            )

        try:
            await message.edit(
                content=expanded,
                allowed_mentions=self._allowed_mentions(self.mentions_enabled),
            )
            self._output(f"Message {message.id} edited.")
        except (discord.Forbidden, discord.HTTPException) as error:
            self._output(f"Edit failed: {error}")

    async def delete_message(self, message_id: str) -> None:
        message = await self._fetch_message(message_id)
        if message is None:
            return

        try:
            await message.delete()
            self._output(f"Message {message.id} deleted.")
        except (discord.Forbidden, discord.HTTPException) as error:
            self._output(f"Delete failed: {error}")

    async def set_pin(self, message_id: str, pinned: bool) -> None:
        message = await self._fetch_message(message_id)
        if message is None:
            return

        try:
            if pinned:
                await message.pin()
                self._output(f"Message {message.id} pinned.")
            else:
                await message.unpin()
                self._output(f"Message {message.id} unpinned.")
        except (discord.Forbidden, discord.HTTPException) as error:
            self._output(f"Pin operation failed: {error}")

    async def handle_command(self, line: str) -> bool:
        command = line.strip()

        if not command:
            return True

        if command in {":quit", ":exit", ":q"}:
            await self.close()
            return False

        if command in {":help", ":h"}:
            self._output(
                "\nCommands:\n"
                "  :list / :reload                refresh channel list\n"
                "  :to <name>                     select a channel (Tab)\n"
                "  :select <number|id|#name>      select a channel\n"
                "  :channel <name>                alias for :to\n"
                "  :all                           select ALL broadcast mode\n"
                "  :all <message>                 broadcast one message\n"
                "  :broadcast <message>           broadcast one message\n"
                "  :suggest [prefix]              show channel suggestions\n"
                "  :people [prefix]               show @mention suggestions\n"
                "  :pick                          show picker guidance\n"
                "  :current / :status             show active target\n"
                "  :mentions [on|off]              enable/disable actual pings\n"
                "  :history [1-100]                show recent messages\n"
                "  :reply <id> <message>           reply to a message\n"
                "  :edit <id> <message>            edit a message the bot can edit\n"
                "  :delete <id>                    delete a message if allowed\n"
                "  :pin <id> / :unpin <id>         pin controls if allowed\n"
                "  :clear                          clear the terminal\n"
                "  :send <message>                  send to active target\n"
                "  :help                            show this help\n"
                "  :quit                            disconnect\n"
                "\nMention examples:\n"
                "  @kps Hello there\n"
                "  @{John Smith} Hello\n"
                "  @all Server update\n"
                "  @here Please check this\n"
                "\nTab completion works for commands, channels and mentions.\n"
            )
            return True

        if command in {":list", ":reload"}:
            await self.refresh_channels()
            self._print_status()
            return True

        if command == ":pick":
            await self.pick_channel()
            self._print_status()
            return True

        if command in {":current", ":status"}:
            self._print_status()
            return True

        if command == ":clear":
            self._output("\033[2J\033[H")
            self._print_status()
            return True

        if command == ":all":
            self._output(self.choose_channel("ALL"))
            self._print_status()
            return True

        if command.startswith(":all "):
            self._output(self.choose_channel("ALL"))
            await self.broadcast_message(command[len(":all ") :])
            return True

        if command.startswith(":broadcast "):
            self._output(self.choose_channel("ALL"))
            await self.broadcast_message(command[len(":broadcast ") :])
            return True

        if command.startswith(":suggest"):
            prefix = command[len(":suggest") :].strip()
            self._print_suggestions(prefix)
            return True

        if command.startswith(":people"):
            prefix = command[len(":people") :].strip()
            self._print_people(prefix)
            return True

        if command.startswith(":mentions"):
            value = command[len(":mentions") :].strip().casefold()
            if value == "on":
                self.mentions_enabled = True
            elif value == "off":
                self.mentions_enabled = False
            elif value:
                self._output("Usage: :mentions [on|off]")
                return True

            self._output(
                "Actual Discord pings are "
                + ("ENABLED." if self.mentions_enabled else "DISABLED.")
            )
            return True

        if command.startswith(":history"):
            count_text = command[len(":history") :].strip() or "20"
            await self.print_history(count_text)
            return True

        if command.startswith(":reply "):
            await self.reply_to_message(command[len(":reply ") :])
            return True

        if command.startswith(":edit "):
            await self.edit_message(command[len(":edit ") :])
            return True

        if command.startswith(":delete "):
            await self.delete_message(command[len(":delete ") :].strip())
            return True

        if command.startswith(":pin "):
            await self.set_pin(command[len(":pin ") :].strip(), True)
            return True

        if command.startswith(":unpin "):
            await self.set_pin(command[len(":unpin ") :].strip(), False)
            return True

        for selector_command in (":to ", ":channel ", ":select "):
            if command.startswith(selector_command):
                self._output(self.choose_channel(command[len(selector_command) :]))
                self._print_status()
                return True

        if command.startswith(":send "):
            await self.send_to_selected(command[len(":send ") :])
            return True

        if command.startswith(":"):
            self._output("Unknown command. Type :help.")
            return True

        # Preserve the convenient old behaviour: bare exact channel names select.
        if self._is_exact_channel_name(command) or command.casefold() in {"all", "*"}:
            self._output(self.choose_channel(command))
            self._print_status()
            return True

        await self.send_to_selected(command)
        return True

    def _make_prompt_session(self) -> PromptSession[str]:
        style = Style.from_dict(
            {
                "bottom-toolbar": "bg:#1f1f1f #c8c8c8",
                "toolbar": "bold",
            }
        )

        return PromptSession(
            history=self._history,
            completer=TerminalCompleter(self),
            complete_while_typing=True,
            bottom_toolbar=self._bottom_toolbar,
            style=style,
        )

    async def _read_console_line(self) -> str:
        if self._prompt_session is None:
            self._prompt_session = self._make_prompt_session()

        # patch_stdout is the critical fix for the original "I can't see what
        # I'm typing" issue: background Discord output is painted above the
        # editable prompt instead of overwriting it.
        with patch_stdout(raw=True):
            return await self._prompt_session.prompt_async(self._prompt())

    async def _console_loop(self) -> None:
        await self.wait_until_ready()

        await self.refresh_channels()
        self._print_status()
        self._output("Type :help for commands. Tab completes channels and @mentions.")

        # Keep the previous convenience of automatically selecting the first
        # readable channel, but do it deterministically.
        if self.selected is None and not self.broadcast_all:
            first = next(
                (choice for choice in self._readable_choices() if choice.can_send),
                None,
            )
            if first is not None:
                self._output(self.choose_channel(str(first.number)))
                self._print_status()

        while not self.is_closed():
            try:
                line = await self._read_console_line()
            except (EOFError, KeyboardInterrupt):
                await self.close()
                return

            try:
                keep_running = await self.handle_command(line)
            except discord.DiscordException as error:
                self._output(f"Discord error: {error}")
                keep_running = True
            except Exception as error:
                # Keep a single bad command from killing the interactive console.
                self._output(f"Command error: {type(error).__name__}: {error}")
                keep_running = True

            if not keep_running:
                return


async def run_console(show_all: bool) -> None:
    token = os.environ.get("DISCORD_TOKEN")

    if not token:
        raise RuntimeError(
            "DISCORD_TOKEN is not available. "
            "Add it as a Replit Secret before running this script."
        )

    client = TerminalChannelConsole(show_all=show_all)

    try:
        await client.start(token)
    finally:
        if not client.is_closed():
            await client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive Discord channel console")
    parser.add_argument(
        "--readable-only",
        action="store_true",
        help="hide channels the bot cannot read",
    )
    args = parser.parse_args()

    try:
        asyncio.run(run_console(not args.readable_only))
    except KeyboardInterrupt:
        print("\nDisconnected.")
    except RuntimeError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
