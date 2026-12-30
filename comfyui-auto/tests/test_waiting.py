"""Whose turn it is, and waiting jobs on disk."""
import uuid

import pytest

from services import waiting


def line(text, last=None):
    """'A A B' → the order they run in, as people."""
    jobs = [{"id": f"{p}{n}", "person": p} for n, p in enumerate(text.split())]
    got = waiting.order(jobs, last or {})
    assert sorted(got) == sorted(j["id"] for j in jobs)
    for p in "ABC":                                     # each one's own jobs stay in order
        mine = [int(i[1:]) for i in got if i[0] == p]
        assert mine == sorted(mine)
    return " ".join(i[0] for i in got)


@pytest.mark.parametrize("added, last, runs", [
    ("A A A B C", {}, "A B C A A"),
    ("A A A B C", {"A": 5.0}, "B C A A A"),              # just served: behind the others
    ("A B C", {"A": 1.0, "B": 3.0, "C": 2.0}, "A C B"),
    ("B A", {}, "B A"),                                  # nobody served: the oldest job
    ("B A", {"A": 2.0, "B": 2.0}, "B A"),
    ("A A B B", {}, "A B A B"),
    ("A", {}, "A"), ("", {}, ""),
])
def test_people_take_turns(added, last, runs):
    assert line(added, last) == runs


def entry(**more):
    return {"id": str(uuid.uuid4()), "person": "name:wren", "browser": "b", "by": "wren", "task": "pulid",
            "params": {"prompt": "é"}, "record": {"v": 1}, "added": 10.0, **more}


def photos(tmp_path, *names):
    out = []
    for n in names:
        (tmp_path / n).write_bytes(n.encode())
        out.append(tmp_path / n)
    return out


def test_a_job_comes_back_as_it_was(tmp_path):
    src = photos(tmp_path, "up-1.PNG", "up-2.jpg")
    kept = waiting.add(entry(), src)
    assert not any(p.exists() for p in src)
    (back,) = waiting.load()
    assert {k: v for k, v in back.items() if k != "v"} == kept
    assert [p.read_bytes() for p in waiting.images(back)] == [b"up-1.PNG", b"up-2.jpg"]
    waiting.mark_running(kept)
    waiting.set_prompt(kept, "p-1")
    (back,) = waiting.load()
    assert (back["state"], back["prompt_id"]) == ("running", "p-1")
    waiting.drop(kept["id"])
    assert list(waiting.ROOT.iterdir()) == [] and waiting.load() == []
    waiting.drop(kept["id"])                             # twice is fine


def test_only_the_servers_user_can_read_it(tmp_path):
    kept = waiting.add(entry(), photos(tmp_path, "a.png"))
    d = waiting.ROOT / kept["id"]
    assert d.stat().st_mode & 0o777 == 0o700
    assert {p.name: p.stat().st_mode & 0o777 for p in d.iterdir()} == {"0.png": 0o600, "job.json": 0o600}


def test_they_load_oldest_first():
    ids = [waiting.add(entry(added=t), [])["id"] for t in (30.0, 10.0, 20.0)]
    assert [e["id"] for e in waiting.load()] == [ids[1], ids[2], ids[0]]


@pytest.mark.parametrize("damage", [
    lambda d: (d / "job.json").unlink(), lambda d: (d / "job.json").write_text("{"),
    lambda d: (d / "job.json").write_text("[]"), lambda d: (d / "job.json").write_text('{"v": 1}'),
    lambda d: (d / "0.png").unlink()])
def test_a_damaged_job_goes_and_the_rest_stay(tmp_path, damage):
    bad = waiting.add(entry(), photos(tmp_path, "a.png"))
    good = waiting.add(entry(), photos(tmp_path, "b.png"))
    damage(waiting.ROOT / bad["id"])
    assert [e["id"] for e in waiting.load()] == [good["id"]]
    assert [d.name for d in waiting.ROOT.iterdir()] == [good["id"]]


def test_a_full_disk_leaves_nothing(tmp_path, monkeypatch):
    def full(_entry):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(waiting, "_write", full)
    with pytest.raises(OSError):
        waiting.add(entry(), photos(tmp_path, "a.png"))
    assert list(waiting.ROOT.iterdir()) == []


@pytest.mark.parametrize("bad", ["../x", "", "nope", str(uuid.uuid4()).upper()])
def test_nothing_but_a_job_id_reaches_the_disk(bad):
    with pytest.raises(ValueError):
        waiting.add(entry(id=bad), [])
    with pytest.raises(ValueError):
        waiting.drop(bad)


def test_other_folders_are_left_alone():
    (waiting.ROOT / "notes").mkdir(parents=True)
    assert waiting.load() == [] and (waiting.ROOT / "notes").is_dir()
