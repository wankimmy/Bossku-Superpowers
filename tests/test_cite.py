import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bossku import cite
from bossku.cite import check_citations, find_citations, render


def cites(text: str) -> list[str]:
    return [c["cite"] for c in find_citations(text)]


class FindTests(unittest.TestCase):
    def test_a_plain_path_and_line_is_found(self):
        self.assertEqual(find_citations("see src/app.py:12 here"),
                         [{"cite": "src/app.py:12", "path": "src/app.py", "start": 12, "end": 12}])

    def test_a_range_is_found(self):
        self.assertEqual(find_citations("src/app.py:12-20"),
                         [{"cite": "src/app.py:12-20", "path": "src/app.py", "start": 12, "end": 20}])

    def test_a_dot_slash_path_is_found(self):
        self.assertEqual(cites("in ./src/app.py:12"), ["./src/app.py:12"])

    def test_a_windows_drive_path_with_forward_slashes_is_found(self):
        self.assertEqual(cites("C:/proj/src/app.py:12"), ["C:/proj/src/app.py:12"])

    def test_a_windows_path_with_backslashes_is_found(self):
        self.assertEqual(cites(r"see C:\proj\src\app.py:12 now"), [r"C:\proj\src\app.py:12"])

    def test_wrappers_and_trailing_punctuation_are_ignored(self):
        for text in ("`src/app.py:12`", "'src/app.py:12'", '"src/app.py:12"', "(src/app.py:12)", "[src/app.py:12]",
                     "src/app.py:12,", "src/app.py:12.", "src/app.py:12;", "src/app.py:12:", "(see src/app.py:12)"):
            with self.subTest(text=text):
                self.assertEqual(cites(text), ["src/app.py:12"])

    def test_a_range_in_parentheses_is_found(self):
        self.assertEqual(cites("(src/app.py:12-20)"), ["src/app.py:12-20"])

    def test_a_markdown_link_target_is_taken_once(self):
        self.assertEqual(cites("[app.py:12](src/app.py:12)"), ["src/app.py:12"])

    def test_a_bare_file_with_an_extension_counts(self):
        self.assertEqual(cites("README.md:3"), ["README.md:3"])

    def test_a_file_without_extension_needs_a_folder(self):
        self.assertEqual(cites("Makefile:3"), [])
        self.assertEqual(cites("tools/Makefile:3"), ["tools/Makefile:3"])

    def test_a_url_with_a_port_is_not_a_citation(self):
        self.assertEqual(cites("open http://localhost:3000 and https://example.com:8443/x"), [])

    def test_a_link_to_a_url_is_not_a_citation(self):
        self.assertEqual(cites("[docs](https://example.com:8443/x.html)"), [])

    def test_times_and_ratios_are_not_citations(self):
        self.assertEqual(cites("at 12:30 in 16:9"), [])

    def test_a_drive_letter_alone_is_not_a_citation(self):
        self.assertEqual(cites("C:12"), [])

    def test_a_version_string_is_not_a_citation(self):
        self.assertEqual(cites("upgrade to v2.15:1"), [])

    def test_a_word_and_a_number_is_not_a_citation(self):
        self.assertEqual(cites("step:3 and Note:1"), [])

    def test_line_zero_is_not_a_citation(self):
        self.assertEqual(cites("src/app.py:0 src/app.py:0-5"), [])

    def test_a_backwards_range_is_not_a_citation(self):
        self.assertEqual(cites("src/app.py:20-12"), [])

    def test_repeats_are_reported_once_in_order_of_first_appearance(self):
        self.assertEqual(cites("b/x.py:2 a/y.py:1 b/x.py:2 `a/y.py:1`"), ["b/x.py:2", "a/y.py:1"])

    def test_unicode_and_spaces_in_a_backticked_path_are_kept(self):
        found = find_citations("see `docs/my file.md:3` and `docs/café/ñ.md:4`")
        self.assertEqual([c["path"] for c in found], ["docs/my file.md", "docs/café/ñ.md"])

    def test_a_line_and_column_gives_the_line(self):
        self.assertEqual(cites("src/app.py:12:5"), ["src/app.py:12"])


class CheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def write(self, rel: str, data: bytes) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_an_existing_line_is_ok(self):
        self.write("src/app.py", b"a\nb\nc\n")
        self.assertEqual(check_citations("src/app.py:3", self.root), {"checked": 1, "ok": 1, "bad": []})

    def test_a_missing_file_is_bad(self):
        result = check_citations("src/app.py:3", self.root)
        self.assertEqual(result["bad"][0]["status"], "missing file")

    def test_a_line_past_the_end_is_out_of_range_with_the_count(self):
        self.write("src/app.py", b"a\nb\n")
        bad = check_citations("src/app.py:3", self.root)["bad"][0]
        self.assertEqual(bad["status"], "line out of range")
        self.assertIn("2 lines", bad["detail"])

    def test_crlf_lines_are_counted_once_each(self):
        self.write("a.txt", b"a\r\nb\r\nc\r\n")
        self.assertEqual(check_citations("a.txt:3", self.root)["ok"], 1)
        self.assertEqual(check_citations("a.txt:4", self.root)["bad"][0]["status"], "line out of range")

    def test_a_last_line_without_a_final_newline_is_counted(self):
        self.write("a.txt", b"a\nb")
        self.assertEqual(check_citations("a.txt:2", self.root)["ok"], 1)
        self.assertEqual(check_citations("a.txt:3", self.root)["ok"], 0)

    def test_an_empty_file_has_no_line_one(self):
        self.write("empty.txt", b"")
        bad = check_citations("empty.txt:1", self.root)["bad"][0]
        self.assertEqual(bad["status"], "line out of range")
        self.assertIn("0 lines", bad["detail"])

    def test_a_file_that_is_not_text_is_never_decoded(self):
        self.write("bin.dat", b"\xff\xfe\x00\n\xff\n")
        self.assertEqual(check_citations("bin.dat:2", self.root)["ok"], 1)

    def test_a_range_fully_inside_is_ok(self):
        self.write("a.txt", b"1\n2\n3\n4\n")
        self.assertEqual(check_citations("a.txt:2-4", self.root)["ok"], 1)

    def test_a_range_partly_outside_is_out_of_range(self):
        self.write("a.txt", b"1\n2\n3\n4\n")
        bad = check_citations("a.txt:3-9", self.root)["bad"][0]
        self.assertEqual(bad["status"], "line out of range")

    def test_dot_dot_escaping_the_project_is_outside_and_not_opened(self):
        outside = self.root.parent / "cite_outside_probe.txt"
        outside.write_text("x\n")
        self.addCleanup(outside.unlink)
        with mock.patch.object(cite, "_line_count") as count:
            bad = check_citations("../cite_outside_probe.txt:1", self.root)["bad"][0]
        self.assertEqual(bad["status"], "outside project")
        count.assert_not_called()

    def test_an_absolute_path_inside_the_project_is_ok(self):
        file = self.write("src/app.py", b"a\n")
        text = f"`{file.as_posix()}:1`"
        self.assertEqual(check_citations(text, self.root)["ok"], 1)

    def test_an_absolute_path_outside_the_project_is_not_opened(self):
        with tempfile.TemporaryDirectory() as other:
            file = Path(other) / "x.py"
            file.write_text("a\n")
            with mock.patch.object(cite, "_line_count") as count:
                bad = check_citations(f"{file.as_posix()}:1", self.root)["bad"][0]
            self.assertEqual(bad["status"], "outside project")
            count.assert_not_called()

    def test_a_directory_named_like_a_file_is_a_missing_file(self):
        (self.root / "weird.py").mkdir()
        bad = check_citations("weird.py:1", self.root)["bad"][0]
        self.assertEqual(bad["status"], "missing file")

    def test_a_path_with_spaces_and_unicode_is_checked(self):
        self.write("docs/my café.md", b"a\nb\nc\n")
        self.assertEqual(check_citations("`docs/my café.md:3`", self.root)["ok"], 1)

    def test_the_basename_hint_names_the_file_elsewhere_in_the_project(self):
        self.write("src/app.py", b"a\n")
        bad = check_citations("lib/app.py:1", self.root)["bad"][0]
        self.assertEqual(bad["status"], "missing file")
        self.assertIn("did you mean src/app.py?", bad["detail"])

    def test_the_basename_hint_skips_dependency_folders(self):
        self.write("node_modules/pkg/app.py", b"a\n")
        bad = check_citations("lib/app.py:1", self.root)["bad"][0]
        self.assertNotIn("did you mean", bad["detail"])

    def test_the_basename_hint_stops_after_the_visit_limit(self):
        for i in range(5):
            self.write(f"d{i}/f.txt", b"a\n")
        self.write("zz/app.py", b"a\n")
        with mock.patch.object(cite, "MAX_VISITED", 1):
            bad = check_citations("lib/app.py:1", self.root)["bad"][0]
        self.assertNotIn("did you mean", bad["detail"])

    def test_a_file_over_the_size_limit_passes_without_being_read(self):
        file = self.write("big.txt", b"a\nb\n")
        with mock.patch.object(cite, "MAX_BYTES", 1), mock.patch.object(Path, "read_bytes") as read:
            result = check_citations("big.txt:99", self.root)
        self.assertEqual(result["ok"], 1)
        read.assert_not_called()
        self.assertTrue(file.exists())

    def test_an_unreadable_file_is_reported_not_raised(self):
        self.write("a.txt", b"a\n")
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError("no")):
            bad = check_citations("a.txt:1", self.root)["bad"][0]
        self.assertEqual((bad["status"], bad["detail"]), ("missing file", "cannot be read"))

    def test_no_citation_means_nothing_checked(self):
        self.assertEqual(check_citations("nothing here", self.root), {"checked": 0, "ok": 0, "bad": []})


class RenderTests(unittest.TestCase):
    def test_all_ok_gives_one_totals_line(self):
        self.assertEqual(render({"checked": 3, "ok": 3, "bad": []}), "3 citations checked: 3 ok, 0 not found")

    def test_one_citation_uses_the_singular(self):
        self.assertEqual(render({"checked": 1, "ok": 1, "bad": []}), "1 citation checked: 1 ok, 0 not found")

    def test_bad_citations_get_a_line_each(self):
        bad = [{"cite": "a.py:9", "status": "line out of range", "detail": "the file has 2 lines"},
               {"cite": "b.py:1", "status": "missing file", "detail": "did you mean src/b.py?"}]
        lines = render({"checked": 12, "ok": 10, "bad": bad}).splitlines()
        self.assertEqual(lines[0], "12 citations checked: 10 ok, 2 not found")
        self.assertEqual(lines[1], "a.py:9: line out of range (the file has 2 lines)")
        self.assertEqual(lines[2], "b.py:1: missing file (did you mean src/b.py?)")

    def test_no_citation_says_so_in_one_line(self):
        text = render({"checked": 0, "ok": 0, "bad": []})
        self.assertEqual(len(text.splitlines()), 1)
        self.assertIn("No file:line citations", text)


class WeakCitationTests(unittest.TestCase):
    """Text that only looks like `file:line` must not send good research back: it counts when the file exists."""

    def check(self, text, files=()):
        with tempfile.TemporaryDirectory() as tmp:
            for rel in files:
                path = Path(tmp) / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("one\ntwo\nthree\n", encoding="utf-8")
            return check_citations(text, Path(tmp))

    def test_a_host_and_port_or_an_image_tag_is_not_a_missing_file(self):
        got = self.check("call api.internal:8080, cache at redis.local:6379, image ghcr.io/acme/app:2, user:1000 "
                         "and /etc/hosts:3")
        self.assertEqual(got, {"checked": 0, "ok": 0, "bad": []})

    def test_a_file_without_a_known_extension_counts_when_it_is_there(self):
        got = self.check("see tools/Makefile:2 and tools/Makefile:9 and bin/console:1", files=["tools/Makefile"])
        self.assertEqual((got["checked"], got["ok"]), (2, 1))
        self.assertEqual(got["bad"], [{"cite": "tools/Makefile:9", "status": "line out of range",
                                       "detail": "the file has 3 lines"}])

    def test_a_code_file_that_is_missing_is_still_reported(self):
        got = self.check("see src/gone.py:1 and notes.md:2")
        self.assertEqual([b["cite"] for b in got["bad"]], ["src/gone.py:1", "notes.md:2"])

    def test_prose_inside_backticks_is_judged_by_its_last_word(self):
        got = self.check("`error raised at bossku/gate.py:2` and `fails in bossku/gone.py:7`", files=["bossku/gate.py"])
        self.assertEqual((got["checked"], got["ok"]), (2, 1))
        self.assertEqual(got["bad"][0]["cite"], "bossku/gone.py:7")

    def test_a_path_with_a_space_is_judged_whole(self):
        got = self.check("`docs/my file.md:2` and `docs/my other.md:1`", files=["docs/my file.md"])
        self.assertEqual((got["checked"], got["ok"]), (2, 1))
        self.assertEqual(got["bad"][0]["cite"], "docs/my other.md:1")

    def test_the_whole_span_wins_when_both_readings_exist(self):
        got = self.check("`docs/my file.md:3`", files=["docs/my file.md", "file.md"])
        self.assertEqual(got, {"checked": 1, "ok": 1, "bad": []})


if __name__ == "__main__":
    unittest.main()
