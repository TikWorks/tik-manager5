"""Filter matching (TM5-157): ranked prefix, word prefix, substring, letters in order."""

from tik_manager5.core.fuzzy import PREFIX, SUBSEQUENCE, SUBSTRING, WORD_PREFIX, best_rank, rank


def test_rank_orders_prefix_word_substring_subsequence():
    assert rank("li", "light") == PREFIX
    assert rank("anim", "shot_anim") == WORD_PREFIX
    assert rank("ani", "companion") == SUBSTRING
    assert rank("chrA", "char_A") == SUBSEQUENCE
    assert rank("", "anything") == PREFIX


def test_letters_out_of_order_never_match_unlike_tm4():
    assert rank("lit", "tail") is None
    assert rank("x", "abc") is None
    assert rank("_", "a_b") == SUBSTRING  # a literal separator still finds itself


def test_every_word_must_match_some_field():
    assert best_rank("hero maya", ["hero_model_main", "Maya", "anil"]) == PREFIX
    assert best_rank("hero anil", ["hero_model_main", "Maya", "anil"]) == PREFIX
    assert best_rank("hero nuke", ["hero_model_main", "Maya", "anil"]) is None
    assert rank("mod rig", "model_rig") == WORD_PREFIX
