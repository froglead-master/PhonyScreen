"""2026-12-11, owner: PhonyScreen crashed during a phone call (access violation, no Python frame). The window came
back from the tray mid-call, the iPhone refused the sound ("a phone or VoIP call is in progress"), and the PC's
audio output, already playing, was left unclosed: Python freed it while PortAudio's thread still called into it."""

import asyncio
import types

import pytest

from pymobiledevice3.exceptions import CoreDeviceError

from phonyscreen import audio, viewer


class FakePlayer:
    made: list = []

    def __init__(self):
        self.closed = False
        FakePlayer.made.append(self)

    def start(self):
        return True

    def set_level(self, level):  # PhonyScreen's own volume (v0.6 R18)
        self.level = level

    def close(self):
        self.closed = True


class Refusing:
    closed = []

    def __init__(self, rsd):
        pass

    async def connect(self):
        pass

    async def start_audio_stream(self, **kw):
        raise CoreDeviceError("A phone or VoIP call is currently in progress")

    async def close(self):
        Refusing.closed.append(True)


class Transport:
    port = 5000

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_a_refused_sound_closes_the_audio_output(monkeypatch):
    FakePlayer.made.clear()
    Refusing.closed.clear()
    transport = Transport()
    monkeypatch.setattr(audio, "AudioPlayer", FakePlayer)
    monkeypatch.setattr(viewer.vs, "DisplayService", Refusing)
    monkeypatch.setattr(viewer.vs, "open_media_receiver", lambda svc, sizes: (transport, "fd00::2"))
    mirror = types.SimpleNamespace(_rsd=None, _sender_ip="fd00::1", _shared_session_id="s", _audio_tasks=[],
                                   player=None, pc_level=1.0)
    with pytest.raises(CoreDeviceError):
        asyncio.run(viewer.LeanMirror._start_lean_audio(mirror))
    assert FakePlayer.made and FakePlayer.made[0].closed  # not left playing for the garbage collector
    assert transport.closed and Refusing.closed == [True]
    assert mirror.player is None and mirror._audio_tasks == []
