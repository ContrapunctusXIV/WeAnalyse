"""Stable anonymisation of a Dataset for share-safe reports.

Rules (deterministic; based on first appearance in ``dataset.messages``):

* Conversation names are replaced by kind-specific labels: ``好友 01``,
  ``好友 02`` ... for friends; ``群聊 01`` ... for groups; ``公众号 01`` ...
  for official accounts; ``未知会话 01`` ... for unknown kinds.  Numbering is
  per conversation kind, in order of first appearance.
* Conversation ids are replaced by opaque tokens (``anon-friend-01`` ...) so
  that an id which embeds a real name cannot leak either.  (The contract
  allows keeping ids; replacing them is the stricter, privacy-preserving
  choice.)
* Non-self senders are replaced per conversation by ``成员 01`` ... in order
  of first appearance within that conversation.  ``我`` and ``系统`` are kept:
  self messages always get sender ``我`` and system messages ``系统``.
* Original conversation names and sender names of length >= 2 are also
  replaced inside message text and warnings.  A known sender name uses the
  label for the message's own conversation; other known names use their
  first-seen label.  Matching is a single-pass longest-match character trie.
  Reserved labels (``我``, ``系统``, ``未知``) and single-character names are
  never substituted in text.
* Text and system messages are scrubbed in full.  Other kinds carry raw
  payloads (XML metadata for image / link / applet messages) that the report
  never shows and that can be tens of KB long: only their first
  ``_ANON_PAYLOAD_CHARS`` (200) characters are kept, and that prefix is
  scrubbed like any other text.  Truncation removes whatever lies beyond the
  prefix, so no original name survives there either, and anonymous exports
  stay small.  This keeps anonymising a 237k-message real export to a few
  seconds instead of minutes.
* ``conversation_kind``, ``is_self``, ``kind``, ``timestamp`` and message
  ordering are preserved.  The input dataset is never mutated.  The source
  path and note are cleared so no local data path or account id leaks.  Private
  media references are always dropped for the same reason.

The mapping is *stable*: the same dataset always yields the same labels, and
labels are built from counters, never from the original name.
"""

from __future__ import annotations

from dataclasses import replace

from .models import CONVERSATION_KINDS, Dataset, Message

__all__ = ["anonymize_dataset"]

_CONVERSATION_PREFIX: dict[str, str] = {
    "friend": "好友",
    "group": "群聊",
    "official": "公众号",
    "unknown": "未知会话",
}

# Placeholder labels that must never be rewritten inside free text.
_RESERVED_TEXT_NAMES = frozenset({"我", "系统", "未知"})


def _text_scrubbable(name: str) -> bool:
    """Whether a name is safe to replace inside free text.

    Pure digit strings (e.g. a sender nicknamed "66") must never be replaced
    inside numbers such as warning counts ("237664" would become garbage).
    They are still anonymised in the structured conversation/sender fields.
    """
    return len(name) >= 2 and name not in _RESERVED_TEXT_NAMES and not name.isdigit()

# Text/system messages are scrubbed in full.  Non-text payloads longer than
# _ANON_PAYLOAD_FULL_LIMIT are cut to their first _ANON_PAYLOAD_CHARS chars
# before scrubbing: raw XML metadata can be tens of KB and is never shown.
_ANON_PAYLOAD_FULL_LIMIT = 800
_ANON_PAYLOAD_CHARS = 200

_TERMINAL = None


def _build_trie(names) -> dict:
    """Build a character trie for single-pass longest-match name scrubbing.

    A single large alternation regex took ~400 s on a 237k-message real dataset
    because a new regex was compiled for every conversation.  The trie is built
    once, needs no regex compilation, and scrubbing makes one pass per text.
    """
    root: dict = {}
    for name in names:
        if not name:
            continue
        node = root
        for char in name:
            node = node.setdefault(char, {})
        node[_TERMINAL] = name
    return root


def _scrub_text(value, trie: dict, global_map: dict[str, str], local_map: dict[str, str] | None = None) -> str:
    """Replace known original names in *value* with their anonymised labels."""
    if not isinstance(value, str) or not value or not trie:
        return value
    out: list[str] = []
    i = 0
    n = len(value)
    emit_from = 0
    while i < n:
        node = trie
        j = i
        matched_name = None
        matched_end = i
        while j < n:
            node = node.get(value[j])
            if node is None:
                break
            j += 1
            if _TERMINAL in node:
                matched_name = node[_TERMINAL]
                matched_end = j
        if matched_name is not None:
            out.append(value[emit_from:i])
            label = None
            if local_map is not None:
                label = local_map.get(matched_name)
            if label is None:
                label = global_map.get(matched_name, matched_name)
            out.append(label)
            i = matched_end
            emit_from = i
        else:
            i += 1
    if emit_from == 0:
        return value
    out.append(value[emit_from:])
    return "".join(out)


def anonymize_dataset(dataset: Dataset) -> Dataset:
    """Return an anonymised copy of *dataset* without mutating the original.

    See the module docstring for the exact mapping and text-scrubbing rules.
    """
    messages = list(dataset.messages)

    conv_labels: dict[str, str] = {}
    conv_ids: dict[str, str] = {}
    conv_names: dict[str, str] = {}
    conv_counters: dict[str, int] = {kind: 0 for kind in CONVERSATION_KINDS}

    for message in messages:
        cid = message.conversation_id
        if cid in conv_labels:
            continue
        kind = message.conversation_kind if message.conversation_kind in CONVERSATION_KINDS else "unknown"
        conv_counters[kind] += 1
        number = conv_counters[kind]
        conv_labels[cid] = f"{_CONVERSATION_PREFIX[kind]} {number:02d}"
        conv_ids[cid] = f"anon-{kind}-{number:02d}"
        conv_names[cid] = message.conversation_name

    sender_labels: dict[tuple[str, str], str] = {}
    sender_counters: dict[str, int] = {}
    for message in messages:
        if message.kind == "system" or message.is_self is True:
            continue
        cid = message.conversation_id
        key = (cid, message.sender)
        if key in sender_labels:
            continue
        sender_counters[cid] = sender_counters.get(cid, 0) + 1
        sender_labels[key] = f"成员 {sender_counters[cid]:02d}"

    # Names that may also occur in free text: conversation names first (so a
    # friend name that doubles as the sender label maps to the conversation
    # label), then sender names.
    global_replacements: dict[str, str] = {}
    for cid, label in conv_labels.items():
        name = conv_names.get(cid)
        cleaned = name.strip() if isinstance(name, str) else ""
        if _text_scrubbable(cleaned):
            global_replacements.setdefault(cleaned, label)
    sender_by_conv: dict[str, dict[str, str]] = {}
    for message in messages:
        if message.kind == "system" or message.is_self is True:
            continue
        label = sender_labels.get((message.conversation_id, message.sender))
        sender = message.sender.strip() if isinstance(message.sender, str) else ""
        if label and _text_scrubbable(sender):
            global_replacements.setdefault(sender, label)
            sender_by_conv.setdefault(message.conversation_id, {})[sender] = label

    # Per-conversation overrides: a sender name that also exists elsewhere is
    # replaced with the label for *this* conversation; all other known original
    # names still fall back to the global (first-seen) label.  The conversation
    # name wins over a sender name with the same text (as before).
    local_overrides: dict[str, dict[str, str]] = {}
    for cid in conv_labels:
        local = dict(sender_by_conv.get(cid, {}))
        name = conv_names.get(cid)
        cleaned = name.strip() if isinstance(name, str) else ""
        if _text_scrubbable(cleaned):
            local[cleaned] = conv_labels[cid]
        local_overrides[cid] = local
    scrub_trie = _build_trie(global_replacements.keys())

    anonymised: list[Message] = []
    for message in messages:
        cid = message.conversation_id
        if message.kind == "system":
            sender = "系统"
        elif message.is_self is True:
            sender = "我"
        else:
            sender = sender_labels[(cid, message.sender)]
        text = message.text
        if isinstance(text, str):
            if message.kind not in ("text", "system") and len(text) > _ANON_PAYLOAD_FULL_LIMIT:
                # Long non-text payloads are raw XML metadata the report never
                # shows.  Keep only a short prefix and scrub that prefix too:
                # truncating (rather than skipping) leaves no original name
                # behind while keeping huge exports fast.
                text = text[:_ANON_PAYLOAD_CHARS]
            text = _scrub_text(text, scrub_trie, global_replacements, local_overrides.get(cid))
        anonymised.append(
            Message(
                timestamp=message.timestamp,
                conversation_id=conv_ids[cid],
                conversation_name=conv_labels[cid],
                conversation_kind=message.conversation_kind,
                is_self=message.is_self,
                sender=sender,
                kind=message.kind,
                text=text,
                media=None,
            )
        )

    warnings = [_scrub_text(item, scrub_trie, global_replacements) for item in (getattr(dataset, "warnings", None) or [])]
    try:
        # Never echo the local data path or an account id in an anonymised report.
        source = replace(dataset.source, path="", note="")
    except Exception:
        source = dataset.source
    return Dataset(anonymised, source, warnings)
