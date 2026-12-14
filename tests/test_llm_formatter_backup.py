"""
LLM_formatter.standardize() unconditionally overwrites extracted_code.py with
whatever the LLM returned, no backup, every time -- this is what silently
destroyed an uncommitted stress-test version of that file in a previous
session (see NOTES.md). backup_before_overwrite() is the fix: copy the
existing file to <name>.bak before it gets replaced. Tested directly against
a temp file so this needs no LLM call and no real extracted_code.py.
"""
import os

from LLM.LLM_formatter import backup_before_overwrite


def test_backup_before_overwrite_copies_existing_file(tmp_path, capsys):
    target = tmp_path / "extracted_code.py"
    target.write_text("ORIGINAL CONTENT")

    backup_before_overwrite(str(target))

    backup = tmp_path / "extracted_code.py.bak"
    assert backup.exists()
    assert backup.read_text() == "ORIGINAL CONTENT"
    assert "WARNING" in capsys.readouterr().out


def test_backup_before_overwrite_is_overwritten_each_call(tmp_path):
    target = tmp_path / "extracted_code.py"
    backup = tmp_path / "extracted_code.py.bak"

    target.write_text("FIRST VERSION")
    backup_before_overwrite(str(target))
    assert backup.read_text() == "FIRST VERSION"

    target.write_text("SECOND VERSION")
    backup_before_overwrite(str(target))
    assert backup.read_text() == "SECOND VERSION"  # not "FIRST VERSION" -- not append-only


def test_backup_before_overwrite_does_nothing_if_target_missing(tmp_path):
    target = tmp_path / "does_not_exist.py"
    backup = tmp_path / "does_not_exist.py.bak"

    backup_before_overwrite(str(target))  # must not raise

    assert not backup.exists()
