"""改名规则测试。"""

import os

import pytest

from rename_tool.rules import (
    RenameOptions,
    clean_stem,
    collect_files,
    natural_key,
    plan_renames,
    plan_renames_for_files,
)


def touch(folder, name, content="x"):
    path = folder / name
    path.write_text(content, encoding="utf-8")
    return path


def test_natural_key_orders_numbers_by_value():
    names = ["照片10.jpg", "照片2.jpg", "照片1.jpg"]
    assert sorted(names, key=natural_key) == ["照片1.jpg", "照片2.jpg", "照片10.jpg"]


def test_prefix_numbering_keeps_extension_and_natural_order(tmp_path):
    touch(tmp_path, "b.txt")
    touch(tmp_path, "a.jpg")
    touch(tmp_path, "c")
    options = RenameOptions(mode="prefix", prefix="假期", separator="_", start=1, digits=3)
    plan = plan_renames(tmp_path, options)

    assert plan.error == ""
    assert [item.info.name for item in plan.items] == ["a.jpg", "b.txt", "c"]
    assert [item.new_name for item in plan.items] == ["假期_001.jpg", "假期_002.txt", "假期_003"]
    assert all(item.status == "ready" for item in plan.items)


def test_prefix_numbering_respects_start_and_digits(tmp_path):
    touch(tmp_path, "one.txt")
    options = RenameOptions(mode="prefix", prefix="A", separator="-", start=8, digits=2)
    item = plan_renames(tmp_path, options).items[0]
    assert item.new_name == "A-08.txt"


def test_illegal_characters_are_replaced(tmp_path):
    touch(tmp_path, "a.txt")
    options = RenameOptions(mode="prefix", prefix='前/缀:名字*?', separator="_")
    new_name = plan_renames(tmp_path, options).items[0].new_name
    assert new_name == "前_缀_名字___001.txt"


def test_clean_stem_strips_trailing_dots_and_spaces():
    assert clean_stem("  name.  ") == "name"
    assert clean_stem("a:b") == "a_b"


def test_replace_is_case_insensitive_and_keeps_extension(tmp_path):
    touch(tmp_path, "IMG_001.JPG")
    options = RenameOptions(mode="replace", find="img", replace="照片")
    plan = plan_renames(tmp_path, options)
    assert plan.items[0].new_name == "照片_001.JPG"


def test_replace_can_be_case_sensitive(tmp_path):
    touch(tmp_path, "IMG_001.JPG")
    options = RenameOptions(mode="replace", find="img", replace="照片", case_sensitive=True)
    plan = plan_renames(tmp_path, options)
    assert plan.items[0].status == "same"


def test_replace_empty_find_returns_error(tmp_path):
    touch(tmp_path, "a.txt")
    plan = plan_renames(tmp_path, RenameOptions(mode="replace", find=""))
    assert "查找内容" in plan.error
    assert plan.items == []


def test_replace_with_empty_text_skips_instead_of_blank_name(tmp_path):
    touch(tmp_path, "未命名.txt")
    options = RenameOptions(mode="replace", find="未命名", replace="")
    plan = plan_renames(tmp_path, options)
    assert plan.items[0].status == "skipped"
    assert plan.items[0].note


def test_unchanged_names_are_marked_same(tmp_path):
    touch(tmp_path, "abc.txt")
    options = RenameOptions(mode="replace", find="abc", replace="abc")
    plan = plan_renames(tmp_path, options)
    assert plan.items[0].status == "same"


def test_conflict_with_hidden_file_gets_auto_number(tmp_path):
    touch(tmp_path, "a.txt")
    hidden = tmp_path / ".隐藏.txt"
    hidden.write_text("secret", encoding="utf-8")
    folder = tmp_path / "文件_001.txt"
    folder.mkdir()

    options = RenameOptions(mode="prefix", prefix="文件", separator="_", digits=3)
    plan = plan_renames(tmp_path, options)
    item = plan.items[0]
    assert item.new_name == "文件_001 (1).txt"
    assert item.adjusted is True
    assert "重名" in item.note


def test_two_files_cannot_get_same_new_name(tmp_path):
    touch(tmp_path, "a.txt")
    touch(tmp_path, "b.txt")
    options = RenameOptions(mode="replace", find="a", replace="相同")
    plan = plan_renames(tmp_path, options)
    names = [item.new_name for item in plan.items]
    assert len(names) == len(set(name.lower() for name in names))


def test_hidden_dot_file_is_skipped(tmp_path):
    touch(tmp_path, "正常.txt")
    touch(tmp_path, ".secret.txt")
    files, reserved, hidden = collect_files(tmp_path)
    assert [info.name for info in files] == ["正常.txt"]
    assert hidden == 1
    assert ".secret.txt" in reserved


@pytest.mark.skipif(os.name != "nt", reason="Windows 隐藏属性")
def test_windows_hidden_attribute_is_skipped(tmp_path):
    import ctypes

    path = touch(tmp_path, "隐藏属性.txt")
    attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
    ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs | 0x2)
    files, reserved, hidden = collect_files(tmp_path)
    assert files == []
    assert hidden == 1
    assert "隐藏属性.txt" in reserved


def test_empty_folder_returns_error(tmp_path):
    plan = plan_renames(tmp_path, RenameOptions())
    assert "没有可以改名" in plan.error


def test_file_selection_only_includes_chosen_files(tmp_path):
    touch(tmp_path, "a.txt")
    touch(tmp_path, "b.txt")
    touch(tmp_path, "c.txt")
    chosen = [tmp_path / "a.txt", tmp_path / "c.txt"]
    plan = plan_renames_for_files(chosen, RenameOptions(mode="prefix", prefix="选中"))

    assert plan.error == ""
    assert [item.info.name for item in plan.items] == ["a.txt", "c.txt"]
    assert [item.new_name for item in plan.items] == ["选中_001.txt", "选中_002.txt"]


def test_file_selection_avoids_unselected_neighbour(tmp_path):
    touch(tmp_path, "a.txt")
    touch(tmp_path, "b.txt")
    plan = plan_renames_for_files(
        [tmp_path / "a.txt"],
        RenameOptions(mode="replace", find="a", replace="b"),
    )

    assert plan.items[0].new_name == "b (1).txt"
    assert plan.items[0].adjusted is True
    assert (tmp_path / "b.txt").exists()


def test_file_selection_from_different_folders_numbers_independently(tmp_path):
    first = tmp_path / "甲"
    second = tmp_path / "乙"
    first.mkdir()
    second.mkdir()
    touch(first, "a.txt")
    touch(second, "b.txt")

    plan = plan_renames_for_files(
        [first / "a.txt", second / "b.txt"],
        RenameOptions(mode="prefix", prefix="组", separator="_", digits=3),
    )

    assert plan.error == ""
    assert sorted(item.new_name for item in plan.items) == ["组_001.txt", "组_002.txt"]
    by_name = {item.info.name: item for item in plan.items}
    assert by_name["a.txt"].info.path.parent == first
    assert by_name["b.txt"].info.path.parent == second
    assert all(item.status == "ready" for item in plan.items)


def test_file_selection_with_missing_files_returns_error(tmp_path):
    plan = plan_renames_for_files([tmp_path / "不存在.txt"], RenameOptions())
    assert "不存在" in plan.error
