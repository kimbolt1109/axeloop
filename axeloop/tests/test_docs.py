"""Guards for the publish-ready repo: overview length, no secrets or local paths, licence files."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", "__pycache__", "results"}
TEXT_SUFFIXES = {".py", ".md", ".json", ".html", ".yml", ".yaml", ".txt", ".sh", ".ps1", ".csv", ".sha256", ""}


def repo_files():
    for path in ROOT.rglob("*"):
        if path.is_file() and not (set(path.relative_to(ROOT).parts) & SKIP_DIRS):
            yield path


class RepoHygieneTests(unittest.TestCase):
    def test_overview_is_at_most_180_characters(self):
        text = (ROOT / "SUBMISSION.md").read_text(encoding="utf-8")
        block = re.search(r"## Project overview.*?```\n(.*?)\n```", text, re.S).group(1).strip()
        self.assertLessEqual(len(block), 180, len(block))
        self.assertGreater(len(block), 100)
        self.assertIn(f"{len(block)} of 180", text)

    def test_no_local_paths_or_user_names_in_published_files(self):
        patterns = [re.compile(p) for p in (r"[A-Za-z]:\\Users\\", r"[A-Za-z]:\\Side projects", r"/Users/[a-z]+/", r"C:/Users/")]
        offenders = []
        for path in repo_files():
            if path.suffix.lower() not in TEXT_SUFFIXES or path.name == "axe.min.js" or path.name.endswith("test_docs.py"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for pattern in patterns:
                if pattern.search(text):
                    offenders.append(str(path.relative_to(ROOT)))
        self.assertEqual(offenders, [])

    def test_no_ai_tool_config_or_secret_files_are_in_the_tree(self):
        banned = {"CLAUDE.md", "AGENTS.md", "GEMINI.md", ".env", ".cursorrules", "settings.local.json"}
        names = {p.name for p in repo_files()}
        self.assertEqual(names & banned, set())
        for path in repo_files():
            parts = set(path.relative_to(ROOT).parts)
            self.assertFalse(parts & {".claude", ".omc", ".claude-flow", ".codex", ".cursor"}, str(path))

    def test_gitignore_env_example_and_licences(self):
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for line in (".env", "__pycache__/", "results/*"):
            self.assertIn(line, ignore)
        self.assertIn("!.env.example", ignore)
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(example, r"(?m)^NEXUS_API_KEY=$")
        licence = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(licence.startswith("MIT License"))
        self.assertIn("kimbolt1109", licence)
        axe_dir = ROOT / "feasibility" / "vendor" / "axe-core-4.4.1" / "package"
        self.assertTrue((axe_dir / "axe.min.js").is_file())
        self.assertIn("Mozilla Public License", (axe_dir / "LICENSE").read_text(encoding="utf-8"))

    def test_disclosure_names_the_ai_agents_generically(self):
        text = (ROOT / "DISCLOSURE.md").read_text(encoding="utf-8")
        self.assertIn("AI coding agents (Claude Code; DeepSeek via Freebuff)", text)

    def test_readme_labels_measured_and_unmeasured_numbers(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("measured on fixtures", text)
        self.assertIn("not yet measured live", text)

    def test_input_hashes_in_the_manifest_match_the_shipped_files(self):
        import hashlib

        checked = 0
        for line in (ROOT / "feasibility" / "INPUTS.sha256").read_text(encoding="utf-8").splitlines():
            match = re.match(r"^([0-9a-f]{64}) \*(.+)$", line)
            if not match:
                continue
            digest = hashlib.sha256((ROOT / match.group(2)).read_bytes()).hexdigest()
            self.assertEqual(digest, match.group(1), match.group(2))
            checked += 1
        self.assertGreaterEqual(checked, 7)

    def test_tracked_files_do_not_contain_a_key_shaped_string(self):
        pattern = re.compile(r"\bfw_[A-Za-z0-9]{20,}\b")
        for path in repo_files():
            if path.suffix.lower() in TEXT_SUFFIXES and path.name != "axe.min.js":
                self.assertIsNone(pattern.search(path.read_text(encoding="utf-8", errors="replace")), str(path))


if __name__ == "__main__":
    unittest.main()
