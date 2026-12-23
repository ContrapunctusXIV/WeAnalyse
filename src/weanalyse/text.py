"""Chinese word segmentation, stopword filtering and bracketed-emoji extraction.

The analytics engine calls :func:`count_words` to turn the text messages of a
dataset into a deterministic word-frequency ranking.

Design notes
------------
* ``jieba`` is the preferred tokeniser.  Its import-time banner is silenced
  (``jieba.setLogLevel``) and the import is lazy, so importing the analytics
  package stays cheap.
* If jieba is not installed (or raises while tokenising) we degrade to a
  deterministic regular-expression tokeniser: ASCII word runs are kept as-is
  and Chinese runs are split into overlapping bigrams.  A warning string is
  returned so the report can tell the user about the degraded mode.
* Words are filtered before counting: length < 2, tokens containing digits,
  pure punctuation, URLs, bracketed emoji names and stopwords are dropped.
  ASCII words are lower-cased; Chinese words are kept as segmented.
* Everything is deterministic: ties are broken by the word itself (Unicode
  code point order).
"""

from __future__ import annotations

import logging
import re
import warnings
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Iterator

__all__ = [
    "DEFAULT_STOPWORDS",
    "EMOJI_BRACKET_RE",
    "WordCountResult",
    "count_words",
    "extract_emojis",
    "is_valid_word",
]

# WeChat text emoji names look like [捂脸], [强], [玫瑰] (1-8 non-space chars).
EMOJI_BRACKET_RE = re.compile(r"\[[^\[\]\s]{1,8}\]")

_URL_RE = re.compile(r"(?:https?://|www\.)[^\s]+", re.IGNORECASE)
_WORD_CHUNK_RE = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z]+")
_VALID_WORD_RE = re.compile(r"^[\u4e00-\u9fffA-Za-z]+$")

_CHINESE_STOPWORDS = """
的 了 在 是 我 有 和 就 不 人 都 一 上 也 很 到 说 要 去 你 会 着 没有 看 好 自己 一个
这 那 他 她 它 们 我们 你们 他们 她们 它们 咱们 大家
这个 那个 这些 那些 这样 那样 这种 那种 这里 那里 这儿 那儿 这么 那么
什么 怎么 怎样 怎么样 为什么 为何 哪里 哪个 哪些 谁
吗 嘛 呢 吧 啊 呀 哦 嗯 啦 呐 呗 噢 喔 唉 哎 诶 欸 呃 额 呵 嘿 喂 哟 哇 咯 喽 哼
不是 就是 还是 但是 可是 不过 然而 因为 所以 因此 如果 那么 虽然 而且 并且 或者 以及 还有 然后 接着 于是 另外 其实 确实 当然
已经 曾经 正在 将要 马上 立刻 现在 一下 一些 一点 一直 一起 一样
非常 特别 十分 比较 更加 最 太 挺 蛮 真的 好像 可能 也许 大概 应该 需要 可以 能够 愿意
觉得 认为 知道 明白 看到 听到 想到 告诉
让 把 被 给 对 跟 向 从 自 由 用 以 于 为 为了 关于 对于 按照 根据 通过 经过 除了 除非
无论 不管 只要 只有 即使 哪怕 甚至 反正 毕竟 究竟 到底 难道 居然 竟然 果然 实在 几乎 差不多
左右 上下 之间 当中 里面 外面 上面 下面 前面 后面 旁边 中间
东西 事情 方面 情况
的话 而已 罢了 之类 等等 什么的 时候 有点 有些 有的 有时候
不会 不能 不要 不用 不行 没事 没什么 没关系 说不定 是不是 好吧 好的 对啊 是吗 嗯嗯
""".split()

_ENGLISH_STOPWORDS = """
a an and are as at be been being but by can could did do does for from had has have he her him his i if in into is it its just like me more most my no not of on or our out over she so some than that the their them then there these they this to too up us was we were what when where which who will with would you your ok okay lol hmm emm hhh
""".split()

DEFAULT_STOPWORDS: frozenset[str] = frozenset(_CHINESE_STOPWORDS + _ENGLISH_STOPWORDS)

_JIEBA_MISSING_WARNING = "未找到可用的 jieba 分词组件，词频统计已降级为正则分词（中文按二元组切分），结果会略显粗糙。"
_JIEBA_FAILED_WARNING = "jieba 分词失败，词频统计已降级为正则分词：{error}"


@dataclass
class WordCountResult:
    """Result of :func:`count_words`."""

    top_words: list[tuple[str, int]] = field(default_factory=list)
    total_tokens: int = 0
    method: str = "regex"
    warnings: list[str] = field(default_factory=list)


def _load_jieba():
    """Import jieba lazily and silence its startup banner; return None if unavailable."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import jieba  # type: ignore[import-not-found]
        try:
            jieba.setLogLevel(logging.ERROR)
        except Exception:  # pragma: no cover - defensive against jieba changes
            pass
        return jieba
    except Exception:
        return None


def _prepare_text(text: str) -> str:
    """Remove URLs and bracketed emoji names before tokenisation."""
    cleaned = _URL_RE.sub(" ", str(text or ""))
    return EMOJI_BRACKET_RE.sub(" ", cleaned)


def is_valid_word(word: str) -> bool:
    """Return True when *word* should participate in the word-frequency ranking."""
    w = str(word or "").strip().lower()
    if len(w) < 2:
        return False
    if w in DEFAULT_STOPWORDS:
        return False
    if "://" in w or w.startswith("www."):
        return False
    if "[" in w or "]" in w:
        return False
    if any(ch.isdigit() for ch in w):
        return False
    if not _VALID_WORD_RE.match(w):
        return False
    return True


def extract_emojis(text: str) -> list[str]:
    """Extract bracketed WeChat emoji names such as ``[捂脸]`` from *text*."""
    return EMOJI_BRACKET_RE.findall(str(text or ""))


def _regex_tokens(text: str) -> Iterator[str]:
    """Fallback tokeniser: ASCII runs as words, Chinese runs as bigrams."""
    for match in _WORD_CHUNK_RE.finditer(text):
        chunk = match.group(0)
        if chunk[0].isascii():
            yield chunk
        elif len(chunk) == 1:
            yield chunk
        else:
            for index in range(len(chunk) - 1):
                yield chunk[index:index + 2]


def _count_with_jieba(texts: list[str], jieba_module) -> tuple[Counter, int]:
    counter: Counter[str] = Counter()
    total = 0
    for text in texts:
        prepared = _prepare_text(text)
        if not prepared.strip():
            continue
        for token in jieba_module.cut(prepared):
            word = str(token).strip().lower()
            if is_valid_word(word):
                counter[word] += 1
                total += 1
    return counter, total


def _count_with_regex(texts: list[str]) -> tuple[Counter, int]:
    counter: Counter[str] = Counter()
    total = 0
    for text in texts:
        prepared = _prepare_text(text)
        for token in _regex_tokens(prepared):
            word = token.strip().lower()
            if is_valid_word(word):
                counter[word] += 1
                total += 1
    return counter, total


def count_words(
    texts: Iterable[str], *, max_words: int = 60, extra_stopwords: Iterable[str] | None = None
) -> WordCountResult:
    """Count filtered word tokens across *texts* and return the top ranking.

    ``total_tokens`` is the number of *valid* tokens (after filtering) and is
    the denominator used for every word share.  ``top_words`` is sorted by
    count descending, then word ascending, and limited to ``max_words``.
    """
    materialised = [str(t or "") for t in texts]
    limit = max(0, int(max_words or 0))
    result_warnings: list[str] = []
    method = "jieba"

    counter: Counter[str] = Counter()
    total = 0
    extra = {str(w).strip().lower() for w in (extra_stopwords or ()) if str(w).strip()}
    jieba_module = _load_jieba() if materialised else None
    if jieba_module is not None:
        try:
            counter, total = _count_with_jieba(materialised, jieba_module)
        except Exception as exc:  # noqa: BLE001 - degrade gracefully, never crash
            counter = Counter()
            total = 0
            jieba_module = None
            method = "regex"
            result_warnings.append(_JIEBA_FAILED_WARNING.format(error=type(exc).__name__))
    if jieba_module is None:
        if materialised:
            if not result_warnings:
                result_warnings.append(_JIEBA_MISSING_WARNING)
            counter, total = _count_with_regex(materialised)
            method = "regex"
        else:
            method = "regex"

    if extra:
        for word in list(counter):
            if word in extra:
                total -= counter.pop(word)
    ranked = sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:limit]
    return WordCountResult(
        top_words=ranked,
        total_tokens=total,
        method=method,
        warnings=result_warnings,
    )
