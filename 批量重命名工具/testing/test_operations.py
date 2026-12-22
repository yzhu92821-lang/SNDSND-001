"""执行改名与撤销的测试。"""

from pathlib import Path

from rename_tool.operations import UndoStore, execute_plan
from rename_tool.rules import FileInfo, PlanItem


def item(old: str, new: str, folder: Path) -> PlanItem:
    path = folder / old
    return PlanItem(
        info=FileInfo(path=path, name=old, stem=Path(old).stem, suffix=Path(old).suffix),
        new_name=new,
        status="ready",
    )


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def actions(result) -> list[tuple[Path, str, str]]:
    return [(change.folder, change.old, change.new) for change in result.renamed]


def test_execute_renames_and_keeps_content(tmp_path):
    write(tmp_path, "a.txt", "内容A")
    result = execute_plan([item("a.txt", "新名字.txt", tmp_path)])

    assert result.errors == []
    assert actions(result) == [(tmp_path, "a.txt", "新名字.txt")]
    assert (tmp_path / "新名字.txt").read_text(encoding="utf-8") == "内容A"
    assert not (tmp_path / "a.txt").exists()


def test_execute_handles_name_swap_without_losing_content(tmp_path):
    write(tmp_path, "a.txt", "AAA")
    write(tmp_path, "b.txt", "BBB")
    items = [item("a.txt", "b.txt", tmp_path), item("b.txt", "a.txt", tmp_path)]
    result = execute_plan(items)

    assert result.errors == []
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "BBB"
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "AAA"
    leftovers = list(tmp_path.glob("~rename-*"))
    assert leftovers == []


def test_execute_never_overwrites_a_file_not_in_the_plan(tmp_path):
    write(tmp_path, "a.txt", "AAA")
    write(tmp_path, "占用.txt", "不能动")
    result = execute_plan([item("a.txt", "占用.txt", tmp_path)])

    assert result.renamed == []
    assert result.errors
    assert (tmp_path / "占用.txt").read_text(encoding="utf-8") == "不能动"
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "AAA"
    assert list(tmp_path.glob("~rename-*")) == []


def test_same_name_item_is_not_touched(tmp_path):
    write(tmp_path, "a.txt", "AAA")
    result = execute_plan([item("a.txt", "a.txt", tmp_path)])
    assert result.renamed == []
    assert result.errors == []


def test_execute_handles_files_from_different_folders(tmp_path):
    first = tmp_path / "甲"
    second = tmp_path / "乙"
    first.mkdir()
    second.mkdir()
    write(first, "a.txt", "AAA")
    write(second, "b.txt", "BBB")
    items = [
        item("a.txt", "甲_001.txt", first),
        item("b.txt", "乙_001.txt", second),
    ]
    result = execute_plan(items)

    assert result.errors == []
    assert result.count == 2
    assert sorted(result.folders) == sorted([first, second])
    assert (first / "甲_001.txt").exists()
    assert (second / "乙_001.txt").exists()


def test_undo_restores_original_names(tmp_path):
    write(tmp_path, "a.txt", "AAA")
    write(tmp_path, "b.txt", "BBB")
    items = [item("a.txt", "x_001.txt", tmp_path), item("b.txt", "x_002.txt", tmp_path)]
    result = execute_plan(items)

    store = UndoStore(tmp_path / "records")
    record_id = store.save(result.renamed)
    undo = store.restore(record_id)

    assert undo.restored == 2
    assert undo.problems == []
    assert (tmp_path / "a.txt").exists()
    assert (tmp_path / "b.txt").exists()
    assert store.records() == []


def test_undo_restores_files_in_multiple_folders(tmp_path):
    first = tmp_path / "甲"
    second = tmp_path / "乙"
    first.mkdir()
    second.mkdir()
    write(first, "a.txt", "AAA")
    write(second, "b.txt", "BBB")
    items = [
        item("a.txt", "x_001.txt", first),
        item("b.txt", "x_002.txt", second),
    ]
    result = execute_plan(items)

    store = UndoStore(tmp_path / "records")
    record_id = store.save(result.renamed)
    undo = store.restore(record_id)

    assert undo.restored == 2
    assert (first / "a.txt").exists()
    assert (second / "b.txt").exists()


def test_undo_skips_when_old_name_is_occupied(tmp_path):
    write(tmp_path, "a.txt", "AAA")
    result = execute_plan([item("a.txt", "x_001.txt", tmp_path)])

    write(tmp_path, "a.txt", "有人新建了同名文件")
    store = UndoStore(tmp_path / "records")
    record_id = store.save(result.renamed)
    undo = store.restore(record_id)

    assert undo.restored == 0
    assert undo.problems
    assert (tmp_path / "x_001.txt").exists()
    remaining = store.records()
    assert len(remaining) == 1
    assert remaining[0]["count"] == 1


def test_undo_record_survives_reload(tmp_path):
    write(tmp_path, "a.txt", "AAA")
    result = execute_plan([item("a.txt", "b.txt", tmp_path)])
    store = UndoStore(tmp_path / "records")
    store.save(result.renamed)

    reloaded = UndoStore(tmp_path / "records")
    records = reloaded.records()
    assert len(records) == 1
    assert records[0]["folder"] == str(tmp_path)
    assert records[0]["items"] == [{"folder": str(tmp_path), "old": "a.txt", "new": "b.txt"}]
