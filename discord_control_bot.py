import asyncio
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template_string, request, url_for

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
DISCORD_GUILD_ID = os.getenv("DISCORD_GUILD_ID")
WEB_PASSWORD = os.getenv("WEB_PASSWORD", "changeme")
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1")
WEB_PORT = int(os.getenv("WEB_PORT", "5000"))
VOUCH_CHANNEL_ID = int(os.getenv("VOUCH_CHANNEL_ID", "0")) or None

RESPONSES_FILE = Path("bot_responses.jsonl")
STATS_CONFIG_FILE = Path("server_stats_channels.json")
VOUCHES_FILE = Path("vouches.json")

intents = discord.Intents.default()
intents.members = True

app = Flask(__name__)

# ── Vouch storage ─────────────────────────────────────────────────────────────

def load_vouches() -> dict:
    if not VOUCHES_FILE.exists():
        return {}
    with VOUCHES_FILE.open("r", encoding="utf-8") as f:
        return json.load(f)

def save_vouches(data: dict) -> None:
    with VOUCHES_FILE.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

def get_user_vouches(user_id: int) -> dict:
    data = load_vouches()
    uid = str(user_id)
    if uid not in data:
        data[uid] = {"count": 0, "vouches": [], "message_id": None, "channel_id": None}
        save_vouches(data)
    return data[uid]

def save_vouch_message(user_id: int, message_id: int, channel_id: int) -> None:
    data = load_vouches()
    uid = str(user_id)
    if uid not in data:
        data[uid] = {"count": 0, "vouches": [], "message_id": None, "channel_id": None}
    data[uid]["message_id"] = message_id
    data[uid]["channel_id"] = channel_id
    save_vouches(data)

def add_vouch(target_id: int, voucher_id: int, voucher_name: str, note: str) -> dict:
    data = load_vouches()
    uid = str(target_id)
    if uid not in data:
        data[uid] = {"count": 0, "vouches": [], "message_id": None, "channel_id": None}
    data[uid]["count"] += 1
    data[uid]["vouches"].append({
        "note": note,
        "voucher_id": voucher_id,
        "voucher_name": voucher_name,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })
    save_vouches(data)
    return data[uid]

def build_vouch_embed(target: discord.Member, vouch_data: dict) -> discord.Embed:
    count = vouch_data["count"]
    recent = vouch_data["vouches"][-5:]

    embed = discord.Embed(color=0x2b2d31)
    embed.set_author(name=target.display_name, icon_url=target.display_avatar.url)
    embed.add_field(name="Vouches", value=f"{target.mention} has **{count}** vouches.", inline=False)
    embed.add_field(name="Vouch Count", value=str(count), inline=False)

    if recent:
        lines = []
        for v in reversed(recent):
            lines.append(f"• {v['note']} - <@{v['voucher_id']}>")
        embed.add_field(name="Recent Vouches", value="\n".join(lines), inline=False)

    embed.set_footer(text=f"vouch-target:{target.id}")
    embed.timestamp = datetime.now(timezone.utc)
    return embed

# ── Vouch UI ──────────────────────────────────────────────────────────────────

class VouchModal(discord.ui.Modal, title="Add a Vouch"):
    note = discord.ui.TextInput(
        label="Vouch note",
        style=discord.TextStyle.short,
        placeholder="e.g. sold 10 skellies",
        max_length=200,
        required=True,
    )

    def __init__(self, target: discord.Member, message: discord.Message):
        super().__init__()
        self.target = target
        self.message = message

    async def on_submit(self, interaction: discord.Interaction):
        vouch_data = add_vouch(
            self.target.id,
            interaction.user.id,
            str(interaction.user),
            str(self.note.value),
        )
        embed = build_vouch_embed(self.target, vouch_data)
        view = VouchView(self.target, self.message)
        await self.message.edit(embed=embed, view=view)
        await interaction.response.send_message("Your vouch has been added!", ephemeral=True)


class VouchButton(discord.ui.Button):
    def __init__(self, target: discord.Member, message: discord.Message = None):
        super().__init__(label="Add Vouch", style=discord.ButtonStyle.success, emoji="✅")
        self.target = target
        self.message = message

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id == self.target.id:
            await interaction.response.send_message("You can't vouch for yourself.", ephemeral=True)
            return
        await interaction.response.send_modal(VouchModal(self.target, self.message))


class VouchView(discord.ui.View):
    def __init__(self, target: discord.Member, message: discord.Message = None):
        super().__init__(timeout=None)
        self.add_item(VouchButton(target, message))

# ── Bot setup ─────────────────────────────────────────────────────────────────

class ControlBot(commands.Bot):
    async def setup_hook(self):
        if DISCORD_GUILD_ID:
            guild = discord.Object(id=int(DISCORD_GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            print(f"Synced {len(synced)} slash command(s) to guild {DISCORD_GUILD_ID}.")
        else:
            synced = await self.tree.sync()
            print(f"Synced {len(synced)} global slash command(s).")

bot = ControlBot(command_prefix="!", intents=intents)

PAGE = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Bot Control</title>
  <style>
    :root {
      color-scheme: dark;
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      --bg: #12091f; --panel: #1b102b; --panel-soft: #25163a; --border: #4b3372;
      --field: #130b20; --text: #f7f8fb; --muted: #aeb6c5; --accent: #a855f7;
      --accent-hover: #9333ea; --success-bg: #10261a; --success-text: #bdf7d0;
      --success-border: #245b37; --error-bg: #30171c; --error-text: #ffd2d7; --error-border: #77323d;
    }
    * { box-sizing: border-box; }
    body { margin: 0; min-height: 100vh; background: linear-gradient(135deg, #12091f 0%, #25123f 48%, #12091f 100%); color: var(--text); padding: 24px; }
    .shell { width: min(920px, 100%); margin: 0 auto; }
    header { display: flex; align-items: center; justify-content: space-between; gap: 18px; margin-bottom: 18px; }
    .brand { display: flex; align-items: center; gap: 12px; }
    .mark { display: grid; place-items: center; width: 44px; height: 44px; border-radius: 8px; background: var(--accent); font-size: 22px; font-weight: 800; box-shadow: 0 12px 28px rgba(168,85,247,0.32); }
    h1, p { margin: 0; }
    h1 { font-size: 32px; line-height: 1.1; }
    .subtitle { margin-top: 6px; color: var(--muted); font-size: 15px; }
    .connection { display: inline-flex; align-items: center; gap: 8px; border: 1px solid var(--border); border-radius: 999px; padding: 9px 13px; background: rgba(23,26,34,0.82); color: #dbe0ea; font-size: 13px; white-space: nowrap; }
    .dot { width: 8px; height: 8px; border-radius: 999px; background: #36d17c; box-shadow: 0 0 0 5px rgba(54,209,124,0.12); }
    main { background: rgba(23,26,34,0.94); border: 1px solid var(--border); border-radius: 8px; box-shadow: 0 24px 70px rgba(0,0,0,0.34); overflow: hidden; }
    .panel-header { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 18px 24px; border-bottom: 1px solid var(--border); background: rgba(29,33,43,0.78); }
    .panel-title { font-size: 16px; font-weight: 750; }
    .panel-note, .hint { color: var(--muted); font-size: 13px; }
    form { padding: 22px 24px 24px; }
    .field { margin-bottom: 16px; }
    label { display: block; margin-bottom: 8px; color: #d8dde8; font-size: 14px; font-weight: 650; }
    input, select, textarea, button { width: 100%; border-radius: 6px; border: 1px solid var(--border); background: var(--field); color: var(--text); padding: 13px 14px; font: inherit; outline: none; }
    input:focus, select:focus, textarea:focus { border-color: #7983ff; box-shadow: 0 0 0 4px rgba(168,85,247,0.22); }
    textarea { min-height: 150px; resize: vertical; line-height: 1.5; }
    button { min-height: 48px; background: var(--accent); border-color: var(--accent); cursor: pointer; font-weight: 800; box-shadow: 0 16px 30px rgba(168,85,247,0.24); }
    button:hover { background: var(--accent-hover); border-color: var(--accent-hover); }
    .status { margin: 0 24px 18px; padding: 13px 14px; border-radius: 6px; background: var(--success-bg); color: var(--success-text); border: 1px solid var(--success-border); font-size: 14px; overflow-wrap: anywhere; }
    .error { background: var(--error-bg); color: var(--error-text); border-color: var(--error-border); }
    .row { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
    .card { margin-bottom: 16px; border: 1px solid var(--border); border-radius: 8px; background: var(--panel-soft); padding: 14px; }
    .toggle-card { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
    .toggle-title { font-size: 14px; font-weight: 750; }
    .toggle-note { margin-top: 3px; color: var(--muted); font-size: 13px; }
    .switch { position: relative; width: 54px; height: 30px; flex: 0 0 auto; }
    .switch input { position: absolute; opacity: 0; width: 1px; height: 1px; }
    .slider { position: absolute; inset: 0; border: 1px solid var(--border); border-radius: 999px; background: #0e1219; cursor: pointer; }
    .slider::before { content: ""; position: absolute; width: 22px; height: 22px; left: 3px; top: 3px; border-radius: 999px; background: #d7ddeb; transition: transform 150ms ease, background 150ms ease; }
    .switch input:checked + .slider { background: rgba(168,85,247,0.18); border-color: var(--accent); }
    .switch input:checked + .slider::before { transform: translateX(24px); background: var(--accent); }
    .hidden { display: none; }
    .footer { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-top: 6px; }
    .send-wrap { width: 190px; flex: 0 0 auto; }
    @media (max-width: 650px) {
      body { padding: 18px; }
      header, .panel-header, .footer { align-items: stretch; flex-direction: column; }
      h1 { font-size: 26px; }
      .connection { width: fit-content; }
      .row { grid-template-columns: 1fr; gap: 0; }
      form, .panel-header { padding: 18px; }
      .status { margin-inline: 18px; }
      .send-wrap { width: 100%; }
    }
  </style>
</head>
<body>
<div class="shell">
  <header>
    <div class="brand">
      <div class="mark">/</div>
      <div>
        <h1>Bot Control</h1>
        <p class="subtitle">Choose a channel, write the message, send it cleanly.</p>
      </div>
    </div>
    <div class="connection"><span class="dot"></span>Local panel</div>
  </header>
  <main>
    <div class="panel-header">
      <div>
        <p class="panel-title">Message Composer</p>
        <p class="panel-note">Only people with the web password can send from here.</p>
      </div>
      <p class="panel-note">Max 2,000 characters</p>
    </div>
    {% if status %}<p class="status">{{ status }}</p>{% endif %}
    {% if error %}<p class="status error">{{ error }}</p>{% endif %}
    <form method="post" action="/send">
      <div class="field">
        <label for="password">Web password</label>
        <input id="password" name="password" type="password" autocomplete="current-password" required>
      </div>
      <div class="row">
        <div class="field">
          <label for="guild_id">Server</label>
          <select id="guild_id" name="guild_id" required>
            {% for guild in guilds %}
            <option value="{{ guild.id }}">{{ guild.name }}</option>
            {% endfor %}
          </select>
        </div>
        <div class="field">
          <label for="channel_id">Channel</label>
          <select id="channel_id" name="channel_id" required>
            <option value="">Loading channels...</option>
          </select>
        </div>
      </div>
      <div class="field">
        <label for="message">Message</label>
        <textarea id="message" name="message" maxlength="2000" placeholder="Type exactly what the bot should say..." required></textarea>
      </div>
      <div class="card toggle-card">
        <div>
          <p class="toggle-title">Send as embed</p>
          <p class="toggle-note">Wraps the message in a clean Discord embed.</p>
        </div>
        <label class="switch" for="use_embed">
          <input id="use_embed" name="use_embed" type="checkbox" value="yes">
          <span class="slider"></span>
        </label>
      </div>
      <div class="card">
        <div class="field">
          <label for="action_type">Audience action</label>
          <select id="action_type" name="action_type">
            <option value="none">No action</option>
            <option value="options">They choose an option</option>
            <option value="response">They submit a response</option>
          </select>
        </div>
        <div class="field hidden" id="options_field">
          <label for="action_options">Options</label>
          <textarea id="action_options" name="action_options" placeholder="One option per line, or separate them with commas. Example: Yes, No, Maybe"></textarea>
        </div>
      </div>
      <div class="footer">
        <p class="hint">Choices and responses are saved in bot_responses.jsonl.</p>
        <div class="send-wrap"><button type="submit">Send Message</button></div>
      </div>
    </form>
  </main>
</div>
<script>
  const guildSelect = document.querySelector("#guild_id");
  const channelSelect = document.querySelector("#channel_id");
  const actionType = document.querySelector("#action_type");
  const optionsField = document.querySelector("#options_field");
  async function loadChannels() {
    channelSelect.innerHTML = '<option value="">Loading channels...</option>';
    const response = await fetch(`/channels/${guildSelect.value}`);
    const channels = await response.json();
    channelSelect.innerHTML = "";
    if (!channels.length) { channelSelect.innerHTML = '<option value="">No text channels found</option>'; return; }
    for (const channel of channels) {
      const option = document.createElement("option");
      option.value = channel.id;
      option.textContent = `#${channel.name}`;
      channelSelect.appendChild(option);
    }
  }
  guildSelect.addEventListener("change", loadChannels);
  actionType.addEventListener("change", () => {
    optionsField.classList.toggle("hidden", actionType.value !== "options");
  });
  if (guildSelect.value) loadChannels();
</script>
</body>
</html>
"""

# ── Helpers ───────────────────────────────────────────────────────────────────

def check_password(password: str) -> bool:
    return password == WEB_PASSWORD

def parse_options(raw_options: str) -> list[str]:
    options = []
    for item in raw_options.replace(",", "\n").splitlines():
        label = item.strip()
        if label and label not in options:
            options.append(label[:100])
    return options[:25]

def save_response(interaction: discord.Interaction, response_type: str, value: str) -> None:
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "type": response_type,
        "value": value,
        "user_id": interaction.user.id,
        "user_name": str(interaction.user),
        "guild_id": interaction.guild_id,
        "channel_id": interaction.channel_id,
        "message_id": interaction.message.id if interaction.message else None,
    }
    with RESPONSES_FILE.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record) + "\n")

class OptionSelect(discord.ui.Select):
    def __init__(self, options: list[str]):
        super().__init__(
            placeholder="Choose an option",
            min_values=1,
            max_values=1,
            options=[discord.SelectOption(label=option, value=option) for option in options],
        )

    async def callback(self, interaction: discord.Interaction):
        choice = self.values[0]
        save_response(interaction, "option", choice)
        await interaction.response.send_message(f"Saved your choice: {choice}", ephemeral=True)

class ResponseModal(discord.ui.Modal, title="Submit a response"):
    response = discord.ui.TextInput(
        label="Your response",
        style=discord.TextStyle.paragraph,
        max_length=1000,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        save_response(interaction, "response", str(self.response.value))
        await interaction.response.send_message("Saved your response.", ephemeral=True)

class ResponseButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="Submit response", style=discord.ButtonStyle.primary)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(ResponseModal())

def build_action_view(action_type: str, raw_options: str = "") -> discord.ui.View | None:
    view = discord.ui.View(timeout=None)
    if action_type == "options":
        options = parse_options(raw_options)
        if not options:
            raise ValueError("Add at least one option for the dropdown.")
        view.add_item(OptionSelect(options))
        return view
    if action_type == "response":
        view.add_item(ResponseButton())
        return view
    return None

# ── Server stats ──────────────────────────────────────────────────────────────

def load_stats_config() -> dict[str, dict[str, int]]:
    if not STATS_CONFIG_FILE.exists():
        return {}
    with STATS_CONFIG_FILE.open("r", encoding="utf-8") as file:
        return json.load(file)

def save_stats_config(config: dict[str, dict[str, int]]) -> None:
    with STATS_CONFIG_FILE.open("w", encoding="utf-8") as file:
        json.dump(config, file, indent=2)

async def get_member_counts(guild: discord.Guild) -> tuple[int, int, int]:
    try:
        if len(guild.members) < (guild.member_count or 0):
            members = [member async for member in guild.fetch_members(limit=None)]
        else:
            members = list(guild.members)
    except discord.DiscordException:
        members = list(guild.members)
    bot_count = sum(1 for member in members if member.bot)
    total_count = guild.member_count or len(members)
    human_count = total_count - bot_count
    return total_count, human_count, bot_count

async def make_stat_channel(guild: discord.Guild, category: discord.CategoryChannel, name: str):
    overwrites = {guild.default_role: discord.PermissionOverwrite(connect=False)}
    bot_member = guild.me or guild.get_member(bot.user.id)
    if bot_member:
        overwrites[bot_member] = discord.PermissionOverwrite(
            connect=True, manage_channels=True, view_channel=True,
        )
    return await guild.create_voice_channel(
        name, category=category, overwrites=overwrites, reason="Server stats channel setup",
    )

async def setup_stats_channels(guild: discord.Guild) -> None:
    total_count, human_count, bot_count = await get_member_counts(guild)
    category = await guild.create_category("SERVER STATS", reason="Server stats category setup")
    all_members = await make_stat_channel(guild, category, f"All Members: {total_count}")
    members = await make_stat_channel(guild, category, f"Members: {human_count}")
    bots = await make_stat_channel(guild, category, f"Bots: {bot_count}")
    config = load_stats_config()
    config[str(guild.id)] = {
        "category_id": category.id,
        "all_members_id": all_members.id,
        "members_id": members.id,
        "bots_id": bots.id,
    }
    save_stats_config(config)

async def update_stats_channels(guild: discord.Guild) -> bool:
    config = load_stats_config().get(str(guild.id))
    if not config:
        return False
    total_count, human_count, bot_count = await get_member_counts(guild)
    names = {
        "all_members_id": f"All Members: {total_count}",
        "members_id": f"Members: {human_count}",
        "bots_id": f"Bots: {bot_count}",
    }
    for key, name in names.items():
        channel = guild.get_channel(config[key])
        if isinstance(channel, discord.VoiceChannel) and channel.name != name:
            await channel.edit(name=name, reason="Server stats update")
    return True

async def send_to_channel(channel_id: int, message: str, use_embed=False, action_type="none", action_options=""):
    channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
    if not isinstance(channel, discord.abc.Messageable):
        raise ValueError("That channel cannot receive messages.")
    view = build_action_view(action_type, action_options)
    if use_embed:
        embed = discord.Embed(description=message, color=discord.Color.blurple())
        sent = await channel.send(embed=embed, view=view)
    else:
        sent = await channel.send(message, view=view)
    return sent.jump_url

# ── Bot events ────────────────────────────────────────────────────────────────

@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print(f"Web control panel: http://{WEB_HOST}:{WEB_PORT}")
    if not refresh_stats_channels.is_running():
        refresh_stats_channels.start()

@bot.event
async def on_member_join(member: discord.Member):
    await update_stats_channels(member.guild)

@bot.event
async def on_member_remove(member: discord.Member):
    await update_stats_channels(member.guild)

@tasks.loop(minutes=10)
async def refresh_stats_channels():
    for guild in bot.guilds:
        await update_stats_channels(guild)

@refresh_stats_channels.before_loop
async def before_refresh_stats_channels():
    await bot.wait_until_ready()

# ── Slash commands ────────────────────────────────────────────────────────────

@bot.tree.command(name="ping", description="Check if the bot is online.")
async def ping(interaction: discord.Interaction):
    await interaction.response.send_message(
        f"Pong! Latency: {round(bot.latency * 1000)}ms", ephemeral=True,
    )

@bot.tree.command(name="help", description="Show the bot command list.")
async def help_command(interaction: discord.Interaction):
    embed = discord.Embed(
        title="Bot Commands",
        description="Here are the basic commands people can use.",
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="Everyone",
        value="/help - Show this command list\n/ping - Check if the bot is online",
        inline=False,
    )
    embed.add_field(
        name="Staff",
        value=(
            "/say - Send messages, embeds, dropdowns, or response buttons\n"
            "/setup_stats - Create server stat channels\n"
            "/update_stats - Refresh server stat channels\n"
            "/vouch - Post a vouch board for a user"
        ),
        inline=False,
    )
    embed.add_field(
        name="Control Panel",
        value="Use the local web app for advanced message controls and response collection.",
        inline=False,
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="setup_stats", description="Create server stats channels.")
@app_commands.checks.has_permissions(manage_channels=True)
async def setup_stats(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("Run this command inside a server.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    await setup_stats_channels(interaction.guild)
    await interaction.followup.send("Created the SERVER STATS category and stat channels.", ephemeral=True)

@bot.tree.command(name="update_stats", description="Refresh server stats channels.")
@app_commands.checks.has_permissions(manage_channels=True)
async def update_stats(interaction: discord.Interaction):
    if interaction.guild is None:
        await interaction.response.send_message("Run this command inside a server.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    updated = await update_stats_channels(interaction.guild)
    if updated:
        await interaction.followup.send("Server stats updated.", ephemeral=True)
    else:
        await interaction.followup.send("Stats channels are not set up yet. Run /setup_stats first.", ephemeral=True)

@bot.tree.command(name="say", description="Make the bot send a message in a channel.")
@app_commands.describe(
    channel="The channel to send to",
    message="What the bot should say",
    embed="Send the message as a Discord embed",
    action="Let people choose an option or submit a response",
    options="For option mode: separate options with commas, like Yes, No, Maybe",
)
@app_commands.choices(
    action=[
        app_commands.Choice(name="No action", value="none"),
        app_commands.Choice(name="They choose an option", value="options"),
        app_commands.Choice(name="They submit a response", value="response"),
    ]
)
@app_commands.checks.has_permissions(manage_messages=True)
async def say(
    interaction: discord.Interaction,
    channel: discord.TextChannel,
    message: app_commands.Range[str, 1, 2000],
    embed: bool = False,
    action: str = "none",
    options: str = "",
):
    try:
        view = build_action_view(action, options)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    if embed:
        message_embed = discord.Embed(description=message, color=discord.Color.blurple())
        await channel.send(embed=message_embed, view=view)
    else:
        await channel.send(message, view=view)
    await interaction.response.send_message(f"Sent your message to {channel.mention}.", ephemeral=True)

@say.error
async def say_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message(
            "You need the Manage Messages permission to use this command.", ephemeral=True,
        )
        return
    await interaction.response.send_message("Something went wrong while sending that message.", ephemeral=True)

# ── /vouch command ────────────────────────────────────────────────────────────

@bot.tree.command(name="vouch", description="Post a vouch board for a user.")
@app_commands.describe(user="The user to show vouches for")
@app_commands.checks.has_permissions(manage_messages=True)
async def vouch_command(interaction: discord.Interaction, user: discord.Member):
    vouch_data = get_user_vouches(user.id)
    await interaction.response.defer(ephemeral=False)

    # Delete old vouch board if one exists
    old_msg_id = vouch_data.get("message_id")
    old_ch_id = vouch_data.get("channel_id")
    if old_msg_id and old_ch_id:
        try:
            old_channel = bot.get_channel(old_ch_id) or await bot.fetch_channel(old_ch_id)
            old_msg = await old_channel.fetch_message(old_msg_id)
            await old_msg.delete()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    embed = build_vouch_embed(user, vouch_data)

    # Post to VOUCH_CHANNEL_ID if set, otherwise post in the current channel
    if VOUCH_CHANNEL_ID:
        post_channel = bot.get_channel(VOUCH_CHANNEL_ID) or await bot.fetch_channel(VOUCH_CHANNEL_ID)
        msg = await post_channel.send(embed=embed)
        await interaction.followup.send(f"Vouch board posted in {post_channel.mention}.", ephemeral=True)
    else:
        msg = await interaction.followup.send(embed=embed, wait=True)

    view = VouchView(user, msg)
    view.children[0].message = msg  # type: ignore
    await msg.edit(embed=embed, view=view)

    save_vouch_message(user.id, msg.id, msg.channel.id)

@vouch_command.error
async def vouch_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message(
            "You need the Manage Messages permission to use this command.", ephemeral=True,
        )
        return
    await interaction.response.send_message("Something went wrong.", ephemeral=True)

# ── Flask routes ──────────────────────────────────────────────────────────────

@app.route("/", methods=["GET"])
def dashboard():
    return render_template_string(
        PAGE,
        guilds=bot.guilds,
        status=request.args.get("status"),
        error=request.args.get("error"),
    )

@app.route("/send", methods=["POST"])
def send_message():
    if not check_password(request.form.get("password", "")):
        return redirect(url_for("dashboard", error="Wrong web password."))
    message = request.form.get("message", "").strip()
    if not message:
        return redirect(url_for("dashboard", error="Message cannot be empty."))
    try:
        channel_id = int(request.form.get("channel_id", ""))
        future = asyncio.run_coroutine_threadsafe(
            send_to_channel(
                channel_id,
                message,
                request.form.get("use_embed") == "yes",
                request.form.get("action_type", "none"),
                request.form.get("action_options", ""),
            ),
            bot.loop,
        )
        jump_url = future.result(timeout=15)
    except Exception as exc:
        return redirect(url_for("dashboard", error=str(exc)))
    return redirect(url_for("dashboard", status=f"Message sent: {jump_url}"))

@app.route("/channels/<int:guild_id>", methods=["GET"])
def list_channels(guild_id: int):
    guild = bot.get_guild(guild_id)
    if guild is None:
        return jsonify([])
    return jsonify([{"id": channel.id, "name": channel.name} for channel in guild.text_channels])

def run_web_app():
    app.run(host=WEB_HOST, port=WEB_PORT, debug=False, use_reloader=False)

async def main():
    if not DISCORD_TOKEN:
        raise RuntimeError("Missing DISCORD_TOKEN. Put it in your .env file.")
    web_thread = threading.Thread(target=run_web_app, daemon=True)
    web_thread.start()
    async with bot:
        await bot.start(DISCORD_TOKEN)

if __name__ == "__main__":
    asyncio.run(main())