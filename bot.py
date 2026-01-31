import discord
from discord import app_commands
from discord.ui import Button, View
import os
import asyncio
import re
import yt_dlp
from collections import deque

# Carrega do arquivo env.txt (em vez de .env)
with open('env.txt', 'r') as f:
    for line in f:
        line = line.strip()
        if line and not line.startswith('#'):
            key, value = line.split('=', 1)
            os.environ[key.strip()] = value.strip()

TOKEN = os.getenv('DISCORD_TOKEN')
if not TOKEN:
    raise ValueError("DISCORD_TOKEN não encontrado no env.txt")

class MusicBot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.voice_states = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.queues: dict[int, deque] = {}
        self.now_playing: dict[int, dict] = {}
        self.loop_mode: dict[int, bool] = {}
        self.control_message: dict[int, discord.Message] = {}
        self.last_command_channel: dict[int, int] = {}

    async def setup_hook(self):
        await self.tree.sync()
        print("Comandos sincronizados!")

    def get_queue(self, guild_id: int) -> deque:
        if guild_id not in self.queues:
            self.queues[guild_id] = deque()
        return self.queues[guild_id]


bot = MusicBot()


class MusicControls(View):
    def __init__(self, bot: MusicBot, guild_id: int):
        super().__init__(timeout=1800)
        self.bot = bot
        self.guild_id = guild_id

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.green, label="Play")
    async def play_button(self, interaction: discord.Interaction, button: Button):
        vc = interaction.guild.voice_client
        if vc and vc.is_paused():
            vc.resume()
            await interaction.response.send_message("▶️ Retomado!", ephemeral=True)
        else:
            await interaction.response.send_message("Não está pausado.", ephemeral=True)

    @discord.ui.button(emoji="⏸️", style=discord.ButtonStyle.secondary, label="Pause")
    async def pause_button(self, interaction: discord.Interaction, button: Button):
        vc = interaction.guild.voice_client
        if vc and vc.is_playing():
            vc.pause()
            await interaction.response.send_message("⏸️ Pausado!", ephemeral=True)
        else:
            await interaction.response.send_message("Nada tocando.", ephemeral=True)

    @discord.ui.button(emoji="⏹️", style=discord.ButtonStyle.red, label="Stop")
    async def stop_button(self, interaction: discord.Interaction, button: Button):
        vc = interaction.guild.voice_client
        if vc:
            vc.stop()
            self.bot.get_queue(self.guild_id).clear()
            self.bot.now_playing.pop(self.guild_id, None)
            self.bot.loop_mode.pop(self.guild_id, None)
            if self.guild_id in self.bot.control_message:
                try:
                    await self.bot.control_message[self.guild_id].delete()
                except:
                    pass
            await interaction.response.send_message("⏹️ Parado.", ephemeral=True)
        else:
            await interaction.response.send_message("Nada tocando.", ephemeral=True)

    @discord.ui.button(emoji="🔁", style=discord.ButtonStyle.blurple, label="Loop")
    async def loop_button(self, interaction: discord.Interaction, button: Button):
        self.bot.loop_mode[self.guild_id] = not self.bot.loop_mode.get(self.guild_id, False)
        status = "ON" if self.bot.loop_mode[self.guild_id] else "OFF"
        await interaction.response.send_message(f"Loop: **{status}**", ephemeral=True)

    @discord.ui.button(emoji="🔄", style=discord.ButtonStyle.primary, label="Replay")
    async def replay_button(self, interaction: discord.Interaction, button: Button):
        vc = interaction.guild.voice_client
        if vc and self.guild_id in self.bot.now_playing:
            if vc.is_playing() or vc.is_paused():
                vc.stop()
            current = self.bot.now_playing[self.guild_id]
            queue = self.bot.get_queue(self.guild_id)
            queue.appendleft(current)
            await interaction.response.send_message("🔄 Replay!", ephemeral=True)
            asyncio.create_task(play_next(interaction.guild))
        else:
            await interaction.response.send_message("Nada para replay.", ephemeral=True)


async def get_youtube_track(query: str) -> dict | None:
    ydl_opts = {'format': 'bestaudio/best', 'noplaylist': True, 'quiet': True}
    if re.match(r'^[A-Za-z0-9_-]{11}$', query.strip()):
        url = f"https://www.youtube.com/watch?v={query}"
    else:
        url = query

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url if url.startswith(('http', 'https')) else f"ytsearch1:{url}", download=False)
            entry = info['entries'][0] if 'entries' in info else info
            return {'title': entry.get('title', query), 'url': entry['url']}
    except Exception as e:
        print(f"[ERRO yt-dlp] {query}: {e}")
        return None


async def play_next(guild: discord.Guild):
    print(f"[DEBUG] play_next chamado em {guild.name}")
    queue = bot.get_queue(guild.id)
    vc = guild.voice_client

    if not vc or not vc.is_connected():
        print("[DEBUG] Não conectado na voz")
        return

    if bot.loop_mode.get(guild.id, False) and guild.id in bot.now_playing:
        track = bot.now_playing[guild.id]
    elif queue:
        track = queue.popleft()
        bot.now_playing[guild.id] = track
    else:
        print("[DEBUG] Fila vazia")
        bot.now_playing.pop(guild.id, None)
        return

    print(f"[PLAY] Tocando: {track['title']}")

    try:
        source = discord.FFmpegPCMAudio(
            track['url'],
            before_options="-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5",
            options="-vn"
        )
        vc.play(source, after=lambda e: asyncio.run_coroutine_threadsafe(play_next(guild), bot.loop))

        embed = discord.Embed(title="Tocando agora", description=f"**{track['title']}**", color=0xff0000)
        view = MusicControls(bot, guild.id)

        channel_id = bot.last_command_channel.get(guild.id)
        channel = guild.get_channel(channel_id) if channel_id else None

        if not channel:
            for ch in guild.text_channels:
                if ch.permissions_for(guild.me).send_messages and ch.type == discord.ChannelType.text:
                    channel = ch
                    break

        if channel:
            try:
                if guild.id in bot.control_message:
                    try:
                        await bot.control_message[guild.id].edit(embed=embed, view=view)
                        print(f"[DEBUG] Editou mensagem em {channel.name}")
                    except discord.NotFound:
                        print("[DEBUG] Mensagem antiga não encontrada → criando nova")
                        msg = await channel.send(embed=embed, view=view)
                        bot.control_message[guild.id] = msg
                    except Exception as e:
                        print(f"[ERRO edit] {e}")
                        msg = await channel.send(embed=embed, view=view)
                        bot.control_message[guild.id] = msg
                else:
                    msg = await channel.send(embed=embed, view=view)
                    bot.control_message[guild.id] = msg
                    print(f"[DEBUG] Nova interface em {channel.name} (ID: {channel.id})")
            except discord.Forbidden:
                print("[ERRO] Sem permissão para enviar/editar no canal")
            except Exception as e:
                print(f"[ERRO ENVIO] {type(e).__name__}: {e}")
        else:
            print("[ERRO] Nenhum canal válido")

    except Exception as e:
        print(f"[ERRO PLAY] {track['title']}: {type(e).__name__} - {str(e)}")
        await play_next(guild)


@bot.tree.command(name="play", description="Toca música do YouTube")
@app_commands.describe(query="Nome / link / ID")
async def play(interaction: discord.Interaction, query: str):
    await interaction.response.defer()

    if not interaction.user.voice or not interaction.user.voice.channel:
        return await interaction.followup.send("Entre em um canal de voz.", ephemeral=True)

    guild = interaction.guild
    vc = guild.voice_client

    if not vc:
        vc = await interaction.user.voice.channel.connect()
    elif vc.channel != interaction.user.voice.channel:
        await vc.move_to(interaction.user.voice.channel)

    track = await get_youtube_track(query)
    if not track:
        return await interaction.followup.send("Não encontrei.", ephemeral=True)

    queue = bot.get_queue(guild.id)
    queue.append(track)

    bot.last_command_channel[guild.id] = interaction.channel_id

    embed = discord.Embed(color=0xff0000)
    embed.description = f"Adicionado: **{track['title']}**"

    if not vc.is_playing() and not vc.is_paused():
        print("[DEBUG] Chamando play_next (fila vazia)")
        await play_next(guild)
    else:
        print("[DEBUG] Já tocando → adicionado na fila")

    await interaction.followup.send(embed=embed)


@bot.event
async def on_ready():
    print(f"Bot online → {bot.user}")


bot.run(TOKEN)