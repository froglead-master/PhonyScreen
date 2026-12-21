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


def types_only(snapshot):
    """What the phone answers to a types-only request (POLICY_ALL_PROMISED): the types, every one promised."""
    items = [{"types": i["types"], "data": {u: dict(PROMISED) for u in i["types"]}} for i in snapshot["pasteboard"]["items"]]
    return {"pasteboard": {"items": items, "metadata": snapshot["pasteboard"]["metadata"]}}


class FakeService:
    """PasteboardService look-alike: the types-only request, the primary-type PULL, then the full one."""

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
        if policy == pb.POLICY_ALL_PROMISED:
            return types_only(self.primary)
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
    assert policies == [pb.POLICY_ALL_PROMISED, pb.POLICY_PROMISE_SECONDARY, None]  # types, primary, everything


def test_text_among_the_primary_types_needs_no_full_pull(monkeypatch):
    primary = snap(item(["public.utf8-plain-text"], {"public.utf8-plain-text": {"data": b"plain"}}))
    content, policies = read(monkeypatch, primary, None)
    assert content.text == "plain" and policies == [pb.POLICY_ALL_PROMISED, pb.POLICY_PROMISE_SECONDARY]


def test_a_file_copy_is_not_pulled_in_full(monkeypatch):
    """A PDF (a dropped file, Files) offers no text or picture type: only its types are asked for, never its data
    (2026-12-21: a 44 MB drop came straight back from the phone, and again at every connection's start)."""
    primary = snap(item(["com.adobe.pdf"], {"com.adobe.pdf": {"data": b"%PDF-1.7"}}))
    content, policies = read(monkeypatch, primary, None)
    assert not content and policies == [pb.POLICY_ALL_PROMISED]


def test_a_link_copy(monkeypatch):
    url = "https://example.com/a?b=c"
    primary = snap(item([pb.UTI_URL, "public.plain-text"], {pb.UTI_URL: {"data": url.encode()}, "public.plain-text": PROMISED}))
    content, policies = read(monkeypatch, primary, None)
    assert content.text == url and len(policies) == 2  # types, then the link itself is the text: no full pull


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


def check(monkeypatch, primary, own=False):
    """The monitor looks at a change: the requests it made, and what it reported as a phone copy."""
    service = FakeService(primary, None)
    monkeypatch.setattr(pb, "PasteboardService", service)
    reported = []
    monitor = pb.PasteboardMonitor(None, reported.append, allow_full_pull=True)
    if own:  # the change a SET of PhonyScreen's made: its reply named it
        monitor._own_changes = [pb._change_id(primary)]
    asyncio.run(monitor._check())
    return service.policies, reported


def test_a_file_on_the_phone_is_never_read(monkeypatch):
    """A dropped file (or any copy without text or a picture) is judged by its types alone."""
    policies, reported = check(monkeypatch, snap(item(["public.content"], {"public.content": {"data": b"x" * 1000}})))
    assert pb.POLICY_PROMISE_SECONDARY not in policies and None not in policies and reported == []


def test_phonyscreens_own_change_is_not_read_back(monkeypatch):
    """A drop, a typed ç or a picture from Windows: recognised by its change number, never pulled again."""
    text = snap(item(["public.utf8-plain-text"], {"public.utf8-plain-text": {"data": b"typed"}}))
    policies, reported = check(monkeypatch, text, own=True)
    assert policies == [pb.POLICY_ALL_PROMISED] and reported == []


def test_a_copy_made_on_the_phone_still_arrives(monkeypatch):
    text = snap(item(["public.utf8-plain-text"], {"public.utf8-plain-text": {"data": "kopya çş".encode()}}))
    policies, reported = check(monkeypatch, text)
    assert [c.text for c in reported] == ["kopya çş"] and pb.POLICY_PROMISE_SECONDARY in policies


def test_a_picture_on_the_phone_is_read(monkeypatch):
    png = snap(item(["public.png"], {"public.png": {"data": b"\x89PNG\r\n\x1a\n" + b"0" * 64}}))
    policies, reported = check(monkeypatch, png)
    assert pb.POLICY_PROMISE_SECONDARY in policies and len(reported) == 1 and reported[0].image is not None


def test_worth_reading_by_types():
    assert phoneclip.worth_reading(snap(item(["public.utf8-plain-text"], {})))
    assert phoneclip.worth_reading(snap(item(["public.html"], {})))
    assert phoneclip.worth_reading(snap(item(["public.jpeg"], {})))
    assert phoneclip.worth_reading(snap(item(["com.apple.webarchive"], {})))
    assert not phoneclip.worth_reading(snap(item(["com.adobe.pdf"], {})))
    assert not phoneclip.worth_reading(snap(item(["public.content"], {})))
    assert not phoneclip.worth_reading(snap())
