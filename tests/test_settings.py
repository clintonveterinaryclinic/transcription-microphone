import os
import threading
from pathlib import Path
from uuid import UUID

import pytest

from transcription_microphone.alsa import Microphone
from transcription_microphone.settings import MistakeError, Settings, SettingsFile, find_mistakes

YETI = Microphone(UUID("d6be6934-c494-5c5c-8569-d40ae661b3bc"), "pci-usb-0:2", "Blue Yeti", card=1, device=0)
OTHER = Microphone(UUID("1c117b0d-7db4-57e8-9e94-9f64186ea274"), "pci-0000:00:1f.3", "HDA Intel PCH", card=0, device=0)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "microphones.yaml"


def test_new_file(path: Path) -> None:
    file = SettingsFile(path)
    assert file.get(YETI.uuid) == Settings()
    assert not path.exists()

    file.add_missing([YETI])
    file.add_missing([YETI, OTHER])
    text = path.read_text()
    assert text.startswith("# The settings of every microphone")
    assert text.endswith(
        """
microphones:
  # Blue Yeti, plugged into pci-usb-0:2
  d6be6934-c494-5c5c-8569-d40ae661b3bc:
    gain_db: 0
    high_pass_hz: 0
    low_pass_hz: 0
  # HDA Intel PCH, plugged into pci-0000:00:1f.3
  1c117b0d-7db4-57e8-9e94-9f64186ea274:
    gain_db: 0
    high_pass_hz: 0
    low_pass_hz: 0
"""
    )
    # Other people can read it
    assert path.stat().st_mode & 0o777 == 0o644
    # Nothing is missing, so it isn't written again
    before = path.stat()
    file.add_missing([YETI, OTHER])
    assert path.stat() == before
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]


def test_update_keeps_what_people_typed(path: Path) -> None:
    path.write_text(
        f"""# mine
microphones:
  {str(YETI.uuid).upper()}: # exam 1
    low_pass_hz: 7000   # hiss
  {OTHER.uuid}:
"""
    )
    path.chmod(0o600)
    file = SettingsFile(path)
    assert file.update(YETI, {"gain_db": 6.5}) == Settings(gain_db=6.5, low_pass_hz=7000)
    assert file.update(OTHER, {"high_pass_hz": 80}) == Settings(high_pass_hz=80)
    text = path.read_text()
    for kept in ("# mine", "# exam 1", "low_pass_hz: 7000   # hiss"):
        assert kept in text
    assert text.lower().count(str(YETI.uuid)) == 1
    assert path.stat().st_mode & 0o777 == 0o600
    # After a restart too
    assert SettingsFile(path).get(YETI.uuid) == Settings(gain_db=6.5, low_pass_hz=7000)
    assert SettingsFile(path).get(OTHER.uuid) == Settings(high_pass_hz=80)


def test_only_comments(path: Path) -> None:
    path.write_text("# mine\n")
    SettingsFile(path).add_missing([YETI])
    assert path.read_text().startswith("# mine\nmicrophones:\n")


def test_reload(path: Path) -> None:
    file = SettingsFile(path)
    file.add_missing([YETI])
    path.write_text(path.read_text().replace("gain_db: 0", "gain_db: 12"))
    file.reload()
    assert file.get(YETI.uuid).gain_db == 12

    # Changed by hand and by a request, without a reload in between
    path.write_text(path.read_text().replace("high_pass_hz: 0", "high_pass_hz: 100"))
    assert file.update(YETI, {"low_pass_hz": 7000}) == Settings(12, 100, 7000)

    path.unlink()
    file.reload()
    assert file.get(YETI.uuid) == Settings()


def test_editor_that_empties_the_file_first(path: Path) -> None:
    file = SettingsFile(path)
    file.update(YETI, {"gain_db": 12})
    text = path.read_text()
    path.write_text("")
    saving = threading.Timer(0.05, path.write_text, [text.replace("12", "13")])
    saving.start()
    assert file.update(YETI, {"high_pass_hz": 80}) == Settings(gain_db=13, high_pass_hz=80)
    saving.join()


def test_link(path: Path) -> None:
    link = path.parent / "link.yaml"
    link.symlink_to(path)
    SettingsFile(link).update(YETI, {"gain_db": 1})
    assert link.is_symlink()
    assert SettingsFile(path).get(YETI.uuid).gain_db == 1


@pytest.mark.parametrize(
    "text",
    [
        "microphones: [",
        "- a",
        "other: 1",
        "microphones: 5",
        "microphones: {not-a-uuid: {}}",
        "microphones: {UUID: 5}",
        "microphones: {UUID: {gain: 5}}",
        "microphones: {UUID: {gain_db: loud}}",
        "microphones: {UUID: {gain_db: 41}}",
        "microphones: {UUID: {gain_db: }}",
        "microphones: {UUID: {gain_db: .nan}}",
        "microphones: {UUID: {gain_db: 1}, UUID: {gain_db: 2}}",
        "microphones: {UUID: {gain_db: 1}, urn:uuid:UUID: {gain_db: 2}}",
    ],
)
def test_mistakes_keep_the_last_settings(path: Path, text: str) -> None:
    file = SettingsFile(path)
    file.update(YETI, {"gain_db": 12})
    good, bad = path.read_text(), text.replace("UUID", str(YETI.uuid))

    path.write_text(bad)
    file.reload()
    assert file.get(YETI.uuid).gain_db == 12
    # Nothing is saved over what someone is still working on
    file.add_missing([OTHER])
    with pytest.raises(MistakeError):
        file.update(YETI, {"gain_db": 1})
    assert path.read_text() == bad

    path.write_text(good.replace("12", "13"))
    file.reload()
    assert file.get(YETI.uuid).gain_db == 13


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")
def test_unable_to_save(path: Path) -> None:
    file = SettingsFile(path)
    file.update(YETI, {"gain_db": 12})
    path.parent.chmod(0o500)
    try:
        file.add_missing([OTHER])
        with pytest.raises(OSError):
            file.update(YETI, {"gain_db": 1})
        assert file.get(YETI.uuid).gain_db == 12
    finally:
        path.parent.chmod(0o700)


def test_find_mistakes() -> None:
    for good in ({}, {"gain_db": -20}, {"gain_db": 40.0}, {"high_pass_hz": 0, "low_pass_hz": 0}):
        assert find_mistakes(good) == {}
    assert find_mistakes({"high_pass_hz": 20, "low_pass_hz": 3000}) == {}
    assert find_mistakes({"high_pass_hz": 500, "low_pass_hz": 7500}) == {}
    for name, bad in {
        "gain_db": (-20.1, 40.1, True, None, "1", float("inf")),
        "high_pass_hz": (-1, 19, 501, 80.5, True),
        "low_pass_hz": (-1, 2999, 7501, 5000.5),
    }.items():
        for value in bad:
            assert list(find_mistakes({name: value})) == [name], (name, value)
