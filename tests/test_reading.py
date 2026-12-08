from pathlib import PurePosixPath

from zhanlu_worker.reading import readable_path


def test_readable_path_reserves_existing_filename_even_when_both_candidates_collide() -> None:
    folder = PurePosixPath("knowledge/dev/project")
    identity = "engineering:operator-fix"
    title = "算子修复：输入／输出？"
    first = readable_path(folder, title, identity, set())
    assert first.name == "算子修复 输入 输出.md"
    second = readable_path(folder, title, identity, {first.as_posix().casefold()})
    assert second != first
    taken = {first.as_posix().casefold(), second.as_posix().casefold()}
    third = readable_path(folder, title, identity, taken)
    assert third.as_posix().casefold() not in taken and third.parent == folder


def test_windows_device_name_is_not_emitted_as_a_note_path() -> None:
    path = readable_path(PurePosixPath("knowledge/tech-stack/general"), "NUL.metrics", "topic:metrics", set())
    assert path.name == "知识 NUL.metrics.md"
