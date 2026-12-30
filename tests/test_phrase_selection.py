"""Whole-word selection must be supported by the rendered page and the actual hit boxes."""

from contextlib import closing
from threading import Event

import pytest

from apps.matches import choices
from core.engine import Session
from tests.test_reflow_reference import ORIGINAL, proof


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("query", ["Check the pier.", "the pier. Record", " ".join(ORIGINAL)])
def test_multiline_whole_words_only(tmp_path, angle, query):
    path = tmp_path / "letter.pdf"
    path.write_bytes(proof(angle=angle))
    with closing(Session(path)) as session:
        words = session.render(0, 1)[0]["words"]
        hits = session.find(0, query, 1, Event(), lambda *_: None)["hits"]
        groups = choices(words, hits, query.upper())
        assert len(groups) == 1
        assert [w[4] for w in groups[0]] == query.split()
        assert not choices(words, hits[1:], query)
        assert not choices(words, [*hits, hits[0]], query)
        assert not choices([*words, groups[0][0]], hits, query)
        assert not choices(words, hits, query[:-1])
        assert not choices(words, hits, query.replace(" ", "  "))
        if len(hits) > 1:
            assert not choices(words, hits[::-1], query)


def test_repeated_phrase_keeps_hit_order_and_avoids_partial_words():
    words = []
    for line in range(2):
        words.extend(
            [[0, line, 1, line + 1, "Our", 0, line, 0], [1, line, 2, line + 1, "bay", 0, line, 1]]
        )
    one = [0, 0, 2, 1]
    two = [0, 1, 2, 2]
    assert choices(words, [two, one], "Our bay") == [words[2:], words[:2]]
    assert choices(words, [[0.01, 0, 2, 1], two], "Our bay") == [words[2:]]
    assert choices(words, [one, two], "Our ba") == []
