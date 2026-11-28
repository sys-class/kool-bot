import asyncio
from types import SimpleNamespace

import discord

from cogs.voice import VoiceCog


class FakeChannel:
    def __init__(self, error=None):
        self.id = 123
        self.name = "/home/test"
        self.members = []
        self.error = error
        self.deleted = False

    async def delete(self, reason=None):
        if self.error:
            raise self.error
        self.deleted = True


def _make_cog(channel):
    cog = VoiceCog.__new__(VoiceCog)

    async def save_channels():
        pass

    cog.bot = SimpleNamespace(
        bot_created_channels={channel.id},
        channel_creators={channel.id: 1},
        get_channel=lambda cid: channel,
        save_channels=save_channels,
        channels_lock=asyncio.Lock(),
    )
    return cog


def _run_cleanup(cog, channel):
    asyncio.run(cog.check_and_cleanup_channel(channel))


def test_cleanup_removes_tracking_on_success():
    channel = FakeChannel()
    cog = _make_cog(channel)
    _run_cleanup(cog, channel)
    assert channel.deleted
    assert channel.id not in cog.bot.bot_created_channels
    assert channel.id not in cog.bot.channel_creators


def test_cleanup_removes_tracking_on_not_found():
    response = SimpleNamespace(status=404, reason="Not Found")
    channel = FakeChannel(error=discord.errors.NotFound(response, "gone"))
    cog = _make_cog(channel)
    _run_cleanup(cog, channel)
    assert channel.id not in cog.bot.bot_created_channels
    assert channel.id not in cog.bot.channel_creators


def test_cleanup_keeps_tracking_on_delete_error():
    channel = FakeChannel(error=RuntimeError("api down"))
    cog = _make_cog(channel)
    _run_cleanup(cog, channel)
    assert channel.id in cog.bot.bot_created_channels
    assert channel.id in cog.bot.channel_creators


def test_cleanup_skips_channel_with_members():
    channel = FakeChannel()
    channel.members = [object()]
    cog = _make_cog(channel)
    _run_cleanup(cog, channel)
    assert not channel.deleted
    assert channel.id in cog.bot.bot_created_channels


# NOOO PLEASE CODECOV DONT MAKE ME VIBECODING TESTS NOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOO


def test_channels_lock_serializes_concurrent_cleanups():
    channel1 = FakeChannel()
    channel1.id = 111
    channel2 = FakeChannel()
    channel2.id = 222

    save_order = []

    async def tracked_save():
        save_order.append("start")
        await asyncio.sleep(0.01)
        save_order.append("end")

    async def run_test():
        cog = VoiceCog.__new__(VoiceCog)
        cog.bot = SimpleNamespace(
            bot_created_channels={111, 222},
            channel_creators={111: 1, 222: 2},
            get_channel=lambda cid: channel1 if cid == 111 else channel2,
            save_channels=tracked_save,
            channels_lock=asyncio.Lock(),  # создаём внутри async-контекста
        )
        await asyncio.gather(
            cog.check_and_cleanup_channel(channel1),
            cog.check_and_cleanup_channel(channel2),
        )

    asyncio.run(run_test())

    assert save_order == ["start", "end", "start", "end"]


def test_cleanup_uses_lock_for_missing_channel():
    channel = FakeChannel()
    channel.id = 999

    lock_acquired = False
    cog = VoiceCog.__new__(VoiceCog)

    async def tracked_save():
        nonlocal lock_acquired
        lock_acquired = True

    async def run_test():

        cog.bot = SimpleNamespace(
            bot_created_channels={999},
            channel_creators={999: 1},
            get_channel=lambda cid: None,
            save_channels=tracked_save,
            channels_lock=asyncio.Lock(),
        )
        await cog.check_and_cleanup_channel(channel)

        assert lock_acquired
        assert 999 not in cog.bot.bot_created_channels

    asyncio.run(run_test())

    assert lock_acquired
    assert 999 not in cog.bot.bot_created_channels


def test_add_target_uses_lock():
    async def run_test():
        cog = VoiceCog.__new__(VoiceCog)

        save_called = False

        async def tracked_save():
            nonlocal save_called
            save_called = True

        cog.bot = SimpleNamespace(
            targets_lock=asyncio.Lock(),
            save_targets=tracked_save,
        )

        from config import TARGET_VOICE_CHANNELS

        TARGET_VOICE_CHANNELS.clear()

        async def fake_send_message(**kwargs):
            return None

        interaction = SimpleNamespace(
            guild_id=123456,
            user=SimpleNamespace(id=1, name="test", display_name="test"),
            response=SimpleNamespace(send_message=fake_send_message),
            guild=SimpleNamespace(
                get_channel=lambda cid: SimpleNamespace(id=cid, mention=f"<#{cid}>")
            ),
        )

        channel = SimpleNamespace(id=789, mention="<#789>")

        await cog.add_target.callback(cog, interaction, channel)

        assert save_called
        assert 789 in TARGET_VOICE_CHANNELS[123456]

    asyncio.run(run_test())


def test_remove_target_uses_lock():
    async def run_test():
        cog = VoiceCog.__new__(VoiceCog)

        save_called = False

        async def tracked_save():
            nonlocal save_called
            save_called = True

        cog.bot = SimpleNamespace(
            targets_lock=asyncio.Lock(),
            save_targets=tracked_save,
        )

        from config import TARGET_VOICE_CHANNELS

        TARGET_VOICE_CHANNELS.clear()
        TARGET_VOICE_CHANNELS[123456] = [789]

        async def fake_send_message(**kwargs):
            return None

        interaction = SimpleNamespace(
            guild_id=123456,
            user=SimpleNamespace(id=1, name="test", display_name="test"),
            response=SimpleNamespace(send_message=fake_send_message),
            guild=SimpleNamespace(
                get_channel=lambda cid: SimpleNamespace(id=cid, mention=f"<#{cid}>")
            ),
        )

        channel = SimpleNamespace(id=789, mention="<#789>")

        await cog.remove_target.callback(cog, interaction, channel)

        assert save_called
        assert 789 not in TARGET_VOICE_CHANNELS.get(123456, [])

    asyncio.run(run_test())
