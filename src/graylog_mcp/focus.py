"""Focus on the current repository's service: tools search that service unless asked for more.

Inside a repository, "errors in the last hour" means this service's errors, not every stream's. The
service comes from ``[focus]`` in the config or is guessed from the repository name by matching it
against the values of the service fields (``application``, ``service``...). Other streams and services
are searched only when asked: ``streams=["*"]``, an explicit stream, or a query that names a service field.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterable, Sequence

# words that often differ between a repository and the service name it logs under
_AFFIXES = ("service", "svc", "server", "api", "app", "backend", "be")
_SERVICE_WORDS = ("service", "svc", "server")  # say nothing anywhere in a name; acme-app-mdm may not be acme-mdm
MIN_SCORE = 0.85
SAME_NAME = 0.95  # the same name up to the affixes
_MIN_STEM = 4  # letters left after an affix is taken off a name written as one word
_MAX_STEM = 40  # characters of a word looked for; the search backend limits the length of a regex
_WORD = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _stem(word: str) -> str:
    """orderroutingservice -> orderrouting: the affixes of a name whose words are run together."""
    for affix in (a for a in _AFFIXES if len(a) > 2):
        if word.endswith(affix) and len(word) - len(affix) >= _MIN_STEM:
            return _stem(word.removesuffix(affix))
    return word


def _words(text: str) -> list[str]:
    """The words that make up a name, without the affixes unless there is nothing else."""
    words = [w.lower() for w in _WORD.split(text) if w]
    kept = [w for w in words if w not in _SERVICE_WORDS]
    while kept and kept[-1] in _AFFIXES:
        kept.pop()
    while kept and kept[0] in _AFFIXES:
        kept.pop(0)
    kept = kept or words
    return [_stem(kept[0])] if len(kept) == 1 else kept


def _without_namespace(words: list[str]) -> str | None:
    """The name without its first word (acme-order-sync: ordersync). One remaining word says too little: gateway is
    not payment-gateway."""
    return _stem("".join(words[1:])) if len(words) > 2 else None


def _score(repo: str, value: str) -> float:
    if _norm(repo) == _norm(value):
        return 1.0
    r, v = _words(repo), _words(value)
    one, other = "".join(r), "".join(v)
    if one and (_stem(one) == _stem(other) or sorted(r) == sorted(v)):
        return SAME_NAME
    if _stem(one) == _without_namespace(v) or _stem(other) == _without_namespace(r):
        return 0.92
    return difflib.SequenceMatcher(None, one, other).ratio()


def name_query(field: str, repo_names: Iterable[str]) -> str | None:
    """A query for the values of ``field`` (already escaped) that hold a repository's name however it is written:
    with or without separators, in any case, its words in any order. The search backend looks regexes up in the
    field's list of values, so this stays cheap over a range whose messages are too many to group."""

    def holds(word: str) -> str:
        letters = "[-_.]?".join(f"[{c}{c.upper()}]" if c.isalpha() else c for c in word[:_MAX_STEM])
        return f"{field}:/.*{letters}.*/"

    names = []
    for repo in repo_names:
        words = [w for w in _words(repo) if len(w) > 1]
        if sum(map(len, words)) >= _MIN_STEM:
            names.append(" AND ".join(holds(w) for w in words))
    return " OR ".join(f"({n})" for n in dict.fromkeys(names)) or None


def guess_service(repo_names: Iterable[str], values: Sequence[str], min_score: float = MIN_SCORE) -> str | None:
    """The service value that clearly matches one of the repository names, else None."""
    scored = sorted(
        ((max(_score(r, v) for r in repo_names), v) for v in values if v and _norm(v)),
        key=lambda item: -item[0],
    )
    if not scored or scored[0][0] < min_score:
        return None
    best, runner_up = scored[0][0], scored[1][0] if len(scored) > 1 else 0.0
    exact_wins = best == 1.0 > runner_up
    if runner_up >= best - 0.03 and not exact_wins:
        return None  # two candidates are as close: do not guess
    return scored[0][1]


def wants_everything(streams: Sequence[str] | None) -> bool:
    return bool(streams) and any(s.strip().lower() in ("*", "all") for s in streams or ())


def mentions_field(query: str | None, fields: Iterable[str]) -> bool:
    """Whether the Lucene query already filters on one of these fields (then the focus steps aside)."""
    return bool(query) and any(re.search(rf"(?<![\w.]){re.escape(name)}\s*:", query or "") for name in fields)
