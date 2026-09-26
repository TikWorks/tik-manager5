import unicodedata

import pytest

from tik.engine import naming
from tik.engine.errors import InvalidName


@pytest.mark.parametrize(
    "name",
    ["CON", "con", "PRN", "AUX", "NUL", "COM1", "com9", "LPT1", "lpt9", "COM¹", "LPT³"],
)
def test_reserved_names_get_suffix(name):
    assert naming.sanitize_component(name) == name + "_"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("CON.txt", "CON_.txt"),
        ("nul.tar.gz", "nul_.tar.gz"),
        ("Com1 .ma", "Com1_.ma"),
    ],
)
def test_reserved_names_with_extension(name, expected):
    assert naming.sanitize_component(name) == expected


@pytest.mark.parametrize("name", ["CONSOLE", "COM10", "LPT0", "COM", "auxiliary", "icon"])
def test_names_that_only_look_reserved_are_kept(name):
    assert naming.sanitize_component(name) == name


def test_illegal_characters_replaced():
    assert naming.sanitize_component('a<b>c:d"e/f\\g|h?i*j') == "a_b_c_d_e_f_g_h_i_j"


def test_control_characters_replaced():
    assert naming.sanitize_component("a\x00b\x1fc\x7fd\te") == "a_b_c_d_e"


def test_trailing_dots_and_spaces_stripped():
    assert naming.sanitize_component("shot. . ") == "shot"
    assert naming.sanitize_component("  lead") == "lead"
    assert naming.sanitize_component("keep inner . dots.x") == "keep inner . dots.x"


def test_nfc_normalization():
    decomposed = unicodedata.normalize("NFD", "Café")
    assert decomposed != "Café"
    assert naming.sanitize_component(decomposed) == "Café"


def test_max_length_truncates_and_restrips():
    assert len(naming.sanitize_component("x" * 300)) == naming.MAX_COMPONENT_LENGTH
    assert naming.sanitize_component("abc. def", max_length=4) == "abc"


@pytest.mark.parametrize("name", ["", "   ", ".", "..", ". ."])
def test_empty_after_sanitizing_is_invalid(name):
    with pytest.raises(InvalidName):
        naming.sanitize_component(name)


def test_non_string_is_invalid():
    with pytest.raises(InvalidName):
        naming.sanitize_component(None)  # type: ignore[arg-type]


def test_case_insensitive_collision():
    assert naming.find_collision("Hero", ["villain", "hero"]) == "hero"
    assert naming.find_collision("hero", ["HERO."]) == "HERO."
    nfd = unicodedata.normalize("NFD", "café")
    assert naming.find_collision("CAFÉ", [nfd]) == nfd
    assert naming.find_collision("hero2", ["hero"]) is None
    assert naming.find_collision("a:b", ["A_B"]) == "A_B"


def test_collision_ignores_unusable_existing_names():
    assert naming.find_collision("x", ["", "..", "y"]) is None


def test_work_file_path():
    path = naming.work_file_path(["SEQ01", "SH010"], "anim", "animation", "maya", "main", 7, "ma")
    assert path == "SEQ01/SH010/anim/animation/maya/main_v007.ma"


def test_work_file_path_sanitizes_every_component():
    path = naming.work_file_path(["CON", "a:b"], "task ", "step.", "maya", "aux", 12, ".MA")
    assert path == "CON_/a_b/task/step/maya/aux__v012.MA"


def test_version_numbers_above_999_keep_all_digits():
    assert naming.version_file_name("w", 1234, ".ma") == "w_v1234.ma"
    with pytest.raises(ValueError):
        naming.version_file_name("w", 0, ".ma")


def test_publish_dir_and_thumbnail():
    assert (
        naming.publish_dir(["SEQ01"], "anim", "animation", "cache", 3)
        == "SEQ01/anim/animation/publish/cache/v003"
    )
    assert (
        naming.thumbnail_path([], "anim", "animation", "maya", "main", 2)
        == "anim/animation/maya/thumbnails/main_v002.jpg"
    )


def test_dcc_named_publish_is_refused():
    with pytest.raises(InvalidName):
        naming.work_file_path([], "t", "s", "Publish", "w", 1, ".ma")


def test_empty_extension_is_invalid():
    with pytest.raises(InvalidName):
        naming.normalize_extension(".")
