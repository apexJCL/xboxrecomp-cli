"""gen_diff: two gen/ trees that differ only in the map's names and in
comments agree; any other change shows.

  uv run pytest tests/test_gen_diff.py
"""

from xboxrecomp_cli import gen_diff

MAP = """
[[symbol]]
addr = 0x00012000
name = "menu_title_main"
kind = "function"
"""

OLD = """/* sub_00012000 */
void sub_00012000(void)
{
    eax = 1; sub_00012000_gen();
}
"""

NEW = """/*
 * menu_title_main (sub_00012000): the title
 */
void menu_title_main(void)
{
    eax = 1;   menu_title_main_gen(); /* a comment */
}
"""


def tree(tmp_path, name, files):
    d = tmp_path / name
    d.mkdir()
    for f, text in files.items():
        (d / f).write_text(text)
    return str(d)


def names(tmp_path):
    p = tmp_path / "symbols.toml"
    p.write_text(MAP)
    return gen_diff.renames([str(p)])


def test_names_and_comments_only(tmp_path):
    old = tree(tmp_path, "old", {"recomp_0000.c": OLD})
    new = tree(tmp_path, "new", {"recomp_0000.c": NEW, "recomp_names.h": "#define X 1\n"})
    assert gen_diff.compare(old, new, names(tmp_path), allow_new=("recomp_names.h",)) == []


def test_a_code_change_shows(tmp_path):
    old = tree(tmp_path, "old", {"recomp_0000.c": OLD})
    new = tree(tmp_path, "new", {"recomp_0000.c": NEW.replace("eax = 1", "eax = 2")})
    got = gen_diff.compare(old, new, names(tmp_path))
    assert len(got) == 1 and got[0][0] == "recomp_0000.c" and "eax = 2" in got[0][1]


def test_new_and_lost_files_show(tmp_path):
    old = tree(tmp_path, "old", {"a.c": "int a;\n"})
    new = tree(tmp_path, "new", {"b.c": "int a;\n"})
    assert gen_diff.compare(old, new, {}) == [
        ("a.c", "only in the old tree"),
        ("b.c", "only in the new tree"),
    ]


def test_functions_mode_allows_new_functions(tmp_path):
    two = OLD + "void sub_00013000(void)\n{\n    eax = 3;\n}\n"
    old = tree(tmp_path, "old", {"recomp_0000.c": OLD})
    new = tree(tmp_path, "new", {"recomp_0000.c": NEW.split("void")[0], "recomp_0001.c": two})
    changed, lost, added, o_lost, _ = gen_diff.compare_functions(old, new, names(tmp_path))
    assert (changed, lost, added, o_lost) == ([], [], ["sub_00013000"], 0)
    bad = tree(tmp_path, "bad", {"recomp_0000.c": OLD.replace("eax = 1", "eax = 9")})
    assert gen_diff.compare_functions(old, bad, {})[0] == ["sub_00012000"]


def test_old_maps_for_a_moved_name(tmp_path):
    # A better import moves a name: the old tree had it at 0x12000, the new
    # one at 0x13000 (and names 0x12000 otherwise).
    o = tmp_path / "old.toml"
    o.write_text('[[symbol]]\naddr = 0x12000\nname = "snd_release"\nkind = "function"\n')
    n = tmp_path / "new.toml"
    n.write_text(
        '[[symbol]]\naddr = 0x13000\nname = "snd_release"\nkind = "function"\n'
        '[[symbol]]\naddr = 0x12000\nname = "snd_release_iface"\nkind = "function"\n'
    )
    old = tree(tmp_path, "old", {"r.c": "void snd_release(void)\n{\n sub_00013000();\n}\n"})
    new = tree(tmp_path, "new", {"r.c": "void snd_release_iface(void)\n{\n snd_release();\n}\n"})
    new_names = gen_diff.renames([str(n)])
    assert gen_diff.compare(old, new, new_names) != []
    assert gen_diff.compare(old, new, new_names, old_names=gen_diff.renames([str(o)])) == []
    got = gen_diff.compare_functions(old, new, new_names, gen_diff.renames([str(o)]))
    assert got[:3] == ([], [], [])
