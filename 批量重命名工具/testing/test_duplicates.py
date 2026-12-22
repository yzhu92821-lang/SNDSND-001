"""查重测试。"""

from rename_tool.duplicates import find_duplicates


def write(folder, name, data):
    path = folder / name
    path.write_bytes(data)
    return path


def test_same_content_is_reported(tmp_path):
    write(tmp_path, "a.txt", b"hello world")
    write(tmp_path, "b.txt", b"hello world")
    write(tmp_path, "c.txt", b"different")

    report = find_duplicates(tmp_path)

    assert len(report.groups) == 1
    assert report.groups[0].size == len(b"hello world")
    assert sorted(path.name for path in report.groups[0].paths) == ["a.txt", "b.txt"]
    assert report.extra_files == 1
    assert report.wasted == len(b"hello world")
    assert report.scanned == 3


def test_zero_byte_files_are_ignored(tmp_path):
    write(tmp_path, "empty1.txt", b"")
    write(tmp_path, "empty2.txt", b"")
    report = find_duplicates(tmp_path)
    assert report.groups == []


def test_same_size_different_content_is_not_duplicate(tmp_path):
    write(tmp_path, "a.txt", b"abc")
    write(tmp_path, "b.txt", b"xyz")
    report = find_duplicates(tmp_path)
    assert report.groups == []


def test_hidden_files_are_skipped(tmp_path):
    write(tmp_path, "a.txt", b"same")
    write(tmp_path, ".hidden.txt", b"same")
    report = find_duplicates(tmp_path)
    assert report.groups == []
    assert report.hidden_skipped == 1


def test_cancel_stops_scanning(tmp_path):
    import threading

    for index in range(6):
        write(tmp_path, f"f{index}.txt", b"same-content")
    cancel = threading.Event()
    cancel.set()
    report = find_duplicates(tmp_path, cancel=cancel)
    assert report.cancelled is True
    assert report.groups == []
