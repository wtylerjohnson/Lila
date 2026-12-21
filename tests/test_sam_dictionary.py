"""Use a system word list for ambiguous product names on Linux as well as Mac."""

from agents.golden_press import sam_lanes


def test_local_hunspell_word_list_after_plain_dictionary(tmp_path, monkeypatch):
    plain = tmp_path / "words"
    fallback = tmp_path / "en_US.dic"
    fallback.write_text("3\nHarbor/SM\nranger/S\nrailway\n", encoding="utf-8")
    monkeypatch.setattr(sam_lanes, "_SYSTEM_DICTIONARIES", (str(plain),))
    monkeypatch.setattr(sam_lanes, "_HUNSPELL_DICTIONARY", fallback)
    monkeypatch.setattr(
        sam_lanes, "_common_word_products", lambda: frozenset({"corpus"})
    )

    words, system = sam_lanes.load_dictionary()
    assert system and words == {"corpus", "harbor", "ranger", "railway"}
    assert not sam_lanes.is_distinctive("Ranger", words)
    assert sam_lanes.is_distinctive("UniqueSystemName", words)
    plain.write_text("Control\n", encoding="utf-8")
    assert sam_lanes.load_dictionary() == ({"corpus", "control"}, True)


def test_missing_or_broken_dictionary_keeps_the_corpus(tmp_path, monkeypatch):
    fallback = tmp_path / "en_US.dic"
    monkeypatch.setattr(sam_lanes, "_SYSTEM_DICTIONARIES", ())
    monkeypatch.setattr(sam_lanes, "_HUNSPELL_DICTIONARY", fallback)
    original = sam_lanes._common_word_products()
    assert original and sam_lanes.load_dictionary() == (original, False)
    for data in (b"", b"2\nunfinished/Q\n", b"bad\nwrong/D\n", b"1\n\xff\n"):
        fallback.write_bytes(data)
        assert sam_lanes.load_dictionary() == (original, False)
