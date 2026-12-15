"""Phone copies whose text wasn't among the primary types (owner 2026-12-15: a phone copy that wouldn't
paste on Windows; the log said "phone clipboard changed (no text)"). pymobiledevice3 reads each item's
primary type only and pulls every representation only when a picture is out of reach; phoneclip makes a
text type out of reach count too, and reads UTF-16 text and links itself."""

import asyncio
import plistlib

from pymobiledevice3.remote.core_device import pasteboard_service as pb

from phonyscreen import phoneclip

phoneclip.install()

PROMISED = {"isPromised": True, "isAvailable": False, "size": 12}


def snap(*items):
    return {"pasteboard": {"items": list(items), "metadata": {"nonce": 1, "changeCount": 7}}}


def item(types, data):
    return {"types": types, "data": data}


class FakeService:
    """PasteboardService look-alike: the primary-type PULL, then the full one."""

    def __init__(self, primary, full):
        self.primary, self.full, self.policies = primary, full, []

    def __call__(self, rsd):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, name=pb.GENERAL_PASTEBOARD, policy=None):
        self.policies.append(policy)
        return self.primary if policy == pb.POLICY_PROMISE_SECONDARY else self.full


def read(monkeypatch, primary, full, allow_full_pull=True):
    service = FakeService(primary, full)
    monkeypatch.setattr(pb, "PasteboardService", service)
    _, content = asyncio.run(pb.read_pasteboard(None, allow_full_pull=allow_full_pull))
    return content, service.policies


def test_text_only_promised_is_pulled_in_full(monkeypatch):
    rtf = "public.rtf"
    primary = snap(item([rtf, "public.utf8-plain-text"], {rtf: {"data": b"{\\rtf1 hi}"}, "public.utf8-plain-text": PROMISED}))
    full = snap(item([rtf, "public.utf8-plain-text"], {rtf: {"data": b"{\\rtf1 hi}"},
                                                       "public.utf8-plain-text": {"data": "Merhaba dünya".encode()}}))
    content, policies = read(monkeypatch, primary, full)
    assert content.text == "Merhaba dünya"
    assert len(policies) == 2  # the primary types, then everything


def test_text_among_the_primary_types_needs_no_full_pull(monkeypatch):
    primary = snap(item(["public.utf8-plain-text"], {"public.utf8-plain-text": {"data": b"plain"}}))
    content, policies = read(monkeypatch, primary, None)
    assert content.text == "plain" and len(policies) == 1


def test_a_file_copy_is_not_pulled_in_full(monkeypatch):
    """A PDF (a dropped file, Files) offers no text type: no full pull, which can stall the phone."""
    primary = snap(item(["com.adobe.pdf"], {"com.adobe.pdf": {"data": b"%PDF-1.7"}}))
    content, policies = read(monkeypatch, primary, None)
    assert not content and len(policies) == 1


def test_a_link_copy(monkeypatch):
    url = "https://example.com/a?b=c"
    primary = snap(item([pb.UTI_URL, "public.plain-text"], {pb.UTI_URL: {"data": url.encode()}, "public.plain-text": PROMISED}))
    content, policies = read(monkeypatch, primary, None)
    assert content.text == url and len(policies) == 1  # the link itself is the text: nothing more to pull


def test_an_archived_link():
    url = "https://example.com/x"
    archived = plistlib.dumps({"$archiver": "NSKeyedArchiver", "$objects": ["$null", {"NS.relative": 2}, url]},
                              fmt=plistlib.FMT_BINARY)
    assert phoneclip.snapshot_other_text(snap(item([pb.UTI_URL], {pb.UTI_URL: {"data": archived}}))) == url


def test_utf16_text():
    raw = "çşğ ı İ".encode("utf-16")  # with its byte-order mark
    assert phoneclip.snapshot_other_text(snap(item(["public.utf16-plain-text"], {"public.utf16-plain-text": {"data": raw}}))) == "çşğ ı İ"
    raw = "abc".encode("utf-16-le")
    assert phoneclip.snapshot_other_text(snap(item(["public.utf16-plain-text"], {"public.utf16-plain-text": {"data": raw}}))) == "abc"


def test_types_for_the_log_never_name_an_app():
    s = snap(item(["com.whatsapp.private", "public.url", "com.apple.flat-rtfd", "net.example.thing"], {}),
             item(["public.url"], {}))
    assert phoneclip.snapshot_types(s) == ["public.url", "com.apple.flat-rtfd", "2 other(s)"]


def test_content_carries_its_types():
    content = pb.PasteboardContent.from_snapshot(snap(item(["com.apple.flat-rtfd"], {"com.apple.flat-rtfd": PROMISED})))
    assert not content and content.types == ["com.apple.flat-rtfd"]
