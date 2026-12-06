"""Filter matching (TM5-157): ranked prefix, word prefix, substring, letters in order."""

from tik_manager5.core.fuzzy import PREFIX, SUBSEQUENCE, SUBSTRING, WORD_PREFIX, best_rank


def test_best_rank_orders_prefix_word_substring_subsequence():
    assert best_rank("li", ["light"]) == PREFIX
    assert best_rank("anim", ["shot_anim"]) == WORD_PREFIX
    assert best_rank("ani", ["companion"]) == SUBSTRING
    assert best_rank("chrA", ["char_A"]) == SUBSEQUENCE
    assert best_rank("", ["anything"]) == PREFIX


def test_letters_out_of_order_never_match_unlike_tm4():
    assert best_rank("lit", ["tail"]) is None
    assert best_rank("x", ["abc"]) is None
    assert best_rank("_", ["a_b"]) == SUBSTRING  # a literal separator still finds itself


def test_every_word_must_match_some_field():
    assert best_rank("hero maya", ["hero_model_main", "Maya", "adam"]) == PREFIX
    assert best_rank("hero adam", ["hero_model_main", "Maya", "adam"]) == PREFIX
    assert best_rank("hero nuke", ["hero_model_main", "Maya", "adam"]) is None
    assert best_rank("mod rig", ["model_rig"]) == WORD_PREFIX


def test_non_ascii_letters_count_as_letters():
    assert best_rank("ğöl", ["lamp"]) is None
    assert best_rank("çk", ["kale"]) is None
    assert best_rank("ödev", ["proje_ödev"]) == WORD_PREFIX
    assert best_rank("çk", ["çok"]) == SUBSEQUENCE
    assert best_rank("шот", ["сцена_шот"]) == WORD_PREFIX
