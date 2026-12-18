"""Finding 8 (EXPERT_SECURITY): the folder connector must not follow symlinks out of the folder (a link to
~/.ssh or to another project would put that text into evidence). Everything lives in tmp_path."""
import os

from contextbridge.connectors.folder import FolderConnector


def test_folder_connector_does_not_follow_symlinks(tmp_path):
    outside = tmp_path / "outside"
    (outside / "deep").mkdir(parents=True)
    (outside / "secret.md").write_text("# Secret\n\nOUTSIDE_FILE_MARKER lives outside the notes folder.\n")
    (outside / "deep" / "more.md").write_text("# More\n\nOUTSIDE_DIR_MARKER lives outside too.\n")
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "ok.md").write_text("# Notes\n\nINSIDE_MARKER: I build data pipelines in Python.\n")
    os.symlink(outside / "secret.md", notes / "link.md")          # file link out of the folder
    os.symlink(outside / "deep", notes / "linked_dir")            # directory link out of the folder
    os.symlink(notes / "ok.md", notes / "self_link.md")           # a link inside the folder is skipped as well
    texts = " ".join(e.text for e in FolderConnector().collect(str(notes)))
    assert "INSIDE_MARKER" in texts
    assert "OUTSIDE_FILE_MARKER" not in texts and "OUTSIDE_DIR_MARKER" not in texts
    assert texts.count("INSIDE_MARKER") == 1
