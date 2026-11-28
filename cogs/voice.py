import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import TARGET_VOICE_CHANNELS, SOURCE_CHANNEL_1
from services import embeds
from services.cooldown import CooldownManager

log = logging.getLogger(__name__)


class VoiceCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.cooldown_manager = CooldownManager()

    async def cog_load(self):
        self.cleanup_task.start()

    async def cog_unload(self):
        self.cleanup_task.cancel()

    @tasks.loop(seconds=600)
    async def cleanup_task(self):
        """Фоновая задача для периодической очистки пустых каналов."""
        try:
            for guild in self.bot.guilds:
                await self.cleanup_empty_home_channels(guild)
        except Exception:
            log.exception("Background cleanup error")

    @cleanup_task.before_loop
    async def before_cleanup(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        guild_id = member.guild.id

        if guild_id in TARGET_VOICE_CHANNELS:
            target_channels = TARGET_VOICE_CHANNELS[guild_id]

            if after.channel and after.channel.id in target_channels:
                if not self.cooldown_manager.is_ready(member.id):
                    channel = self.bot.get_channel(SOURCE_CHANNEL_1)
                    if channel:
                        try:
                            await channel.send(
                                f"Пользователь {member.name} атакует войсы!!"
                            )
                        except Exception:
                            log.exception("Warning error")
                    return

                category = after.channel.category
                voice_channel = await self.create_custom_voice_channel(
                    member.guild, category, member
                )

                if voice_channel:
                    try:
                        await member.move_to(voice_channel)
                        
                        # ЗАЩИЩЕННАЯ СЕКЦИЯ: мутация + сохранение
                        async with self.bot.channels_lock:
                            self.bot.channel_creators[voice_channel.id] = member.id
                            self.bot.bot_created_channels.add(voice_channel.id)
                            self.cooldown_manager.consume(member.id)
                            await self.bot.save_channels()
                            
                    except Exception:
                        log.exception("Move error")
                        try:
                            await voice_channel.delete()
                        except discord.HTTPException:
                            pass

        if before.channel and before.channel.id in self.bot.bot_created_channels:
            await self.check_and_cleanup_channel(before.channel)

    async def create_custom_voice_channel(self, guild, category, creator):
        """Создает кастомный голосовой канал"""
        try:
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(
                    connect=True, view_channel=True
                ),
                creator: discord.PermissionOverwrite(
                    connect=True,
                    view_channel=True,
                    mute_members=True,
                    manage_channels=True,
                ),
            }

            voice_channel = await guild.create_voice_channel(
                name=f"/home/{creator.name}"[:100],
                category=category,
                overwrites=overwrites,
                reason="Автоматическое создание домашнего канала",
            )

            return voice_channel
        except Exception:
            log.exception("Create channel error")
            return None

    async def check_and_cleanup_channel(self, channel):
        """Проверяет канал и удаляет его если он пустой и создан ботом"""
        if channel.id not in self.bot.bot_created_channels:
            return

        channel_obj = self.bot.get_channel(channel.id)
        if not channel_obj:
            # ЗАЩИЩЕННАЯ СЕКЦИЯ
            async with self.bot.channels_lock:
                self.bot.bot_created_channels.discard(channel.id)
                self.bot.channel_creators.pop(channel.id, None)
                await self.bot.save_channels()
            return

        if channel_obj.members:
            return

        try:
            await channel_obj.delete(reason="Пустой канал созданный ботом")
            log.info("Удален пустой канал: %s", channel.name)
        except discord.errors.NotFound:
            log.info("Канал %s уже удален.", channel.name)
        except Exception:
            log.exception("Cleanup error")
            return

        # ЗАЩИЩЕННАЯ СЕКЦИЯ
        async with self.bot.channels_lock:
            self.bot.bot_created_channels.discard(channel.id)
            self.bot.channel_creators.pop(channel.id, None)
            await self.bot.save_channels()

    async def cleanup_empty_home_channels(self, guild):
        """Удаляет все пустые войсы созданные ботом."""
        channels_to_clean = []

        for channel in guild.voice_channels:
            if channel.id in self.bot.bot_created_channels and not channel.members:
                channels_to_clean.append(channel)

        cleanup_tasks = []
        for channel in channels_to_clean:
            cleanup_tasks.append(self.check_and_cleanup_channel(channel))

        if cleanup_tasks:
            # asyncio.gather запустит их параллельно, но channels_lock должен делать так, чтобы save_channels() выполнялся последовательно
            await asyncio.gather(*cleanup_tasks, return_exceptions=True)

    @app_commands.command(
        name="targets", description="Показывает целевые войс-каналы на сервере"
    )
    async def show_targets(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id

        if guild_id not in TARGET_VOICE_CHANNELS or not TARGET_VOICE_CHANNELS[guild_id]:
            await interaction.response.send_message(
                embed=embeds.err("целевых каналов нет", user=interaction.user),
                ephemeral=True,
            )
            return

        lines = []
        for i, channel_id in enumerate(TARGET_VOICE_CHANNELS[guild_id], 1):
            channel = interaction.guild.get_channel(channel_id)
            name = channel.mention if channel else f"`не найден` · {channel_id}"
            lines.append(f"`{i:02d}`  {name}")

        await interaction.response.send_message(
            embed=embeds.voice(
                title="целевые каналы",
                description="\n".join(lines),
                user=interaction.user,
            )
        )

    @app_commands.command(
        name="addtarget", description="Добавляет войс-канал в целевые"
    )
    @app_commands.describe(channel="Голосовой канал для добавления")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.default_permissions(administrator=True)
    async def add_target(
        self, interaction: discord.Interaction, channel: discord.VoiceChannel
    ):
        guild_id = interaction.guild_id
        channel_id = channel.id
        already_exists = False

        # ЗАЩИЩЕННАЯ СЕКЦИЯ: проверяем и мутируем под локом
        async with self.bot.targets_lock:
            if guild_id not in TARGET_VOICE_CHANNELS:
                TARGET_VOICE_CHANNELS[guild_id] = []

            if channel_id in TARGET_VOICE_CHANNELS[guild_id]:
                already_exists = True
            else:
                TARGET_VOICE_CHANNELS[guild_id].append(channel_id)
                await self.bot.save_targets()

        if already_exists:
            await interaction.response.send_message(
                embed=embeds.err(
                    f"{channel.mention} уже в целевых", user=interaction.user
                ),
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                embed=embeds.ok(
                    description=f"добавлен · {channel.mention}", user=interaction.user
                )
            )

    @add_target.error
    async def add_target_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ):
        if isinstance(error, app_commands.MissingPermissions):
            msg = "недостаточно прав"
        else:
            msg = "что-то пошло не так"
            log.error("Add target error: %s", error)
        await interaction.response.send_message(
            embed=embeds.err(msg, user=interaction.user),
            ephemeral=True,
        )

    @app_commands.command(
        name="removetarget", description="Удаляет войс-канал из целевых"
    )
    @app_commands.describe(channel="Голосовой канал для удаления")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.default_permissions(administrator=True)
    async def remove_target(
        self, interaction: discord.Interaction, channel: discord.VoiceChannel
    ):
        guild_id = interaction.guild_id
        channel_id = channel.id
        error_msg = None

        # ЗАЩИЩЕННАЯ СЕКЦИЯ
        async with self.bot.targets_lock:
            if guild_id not in TARGET_VOICE_CHANNELS or not TARGET_VOICE_CHANNELS[guild_id]:
                error_msg = "целевых каналов нет"
            elif channel_id not in TARGET_VOICE_CHANNELS[guild_id]:
                error_msg = "канал не в целевых"
            else:
                TARGET_VOICE_CHANNELS[guild_id].remove(channel_id)
                if not TARGET_VOICE_CHANNELS[guild_id]:
                    del TARGET_VOICE_CHANNELS[guild_id]
                await self.bot.save_targets()

        if error_msg:
            await interaction.response.send_message(
                embed=embeds.err(error_msg, user=interaction.user),
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                embed=embeds.ok(
                    description=f"удалён · {channel.mention}", user=interaction.user
                )
            )

    @remove_target.error
    async def remove_target_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ):
        if isinstance(error, app_commands.MissingPermissions):
            msg = "недостаточно прав"
        else:
            msg = "что-то пошло не так"
            log.error("Remove target error: %s", error)
        await interaction.response.send_message(
            embed=embeds.err(msg, user=interaction.user),
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(VoiceCog(bot))