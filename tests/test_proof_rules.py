"""The always-on proof rules in AGENTS.md: each names a skill that exists, holds the method, and loads for real prompts."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from bossku.hint import pick_skills
from bossku.skills import _contains, skill_folder

ROOT = Path(__file__).resolve().parents[1]

# prompt -> the skill the prompt hook must name first
PROMPTS = {
    "make a verify skill for this repo so any agent can run the app and prove it works": "bosskuai-verify-recipe",
    "create a feature map of the app and how to test each feature": "bosskuai-verify-recipe",
    "update the verification recipe, the app changed since we wrote it": "bosskuai-verify-recipe",
    "what could this change break somewhere else": "bosskuai-codebase-analysis",
    "what is the blast radius of this change": "bosskuai-codebase-analysis",
    "is it safe to merge this small diff, prove it": "bosskuai-codebase-analysis",
    "apa yang boleh rosak kalau merge ni": "bosskuai-codebase-analysis",
    "I benchmarked it and it is 30% faster, is that number right": "bosskuai-performance-profiling",
    "check my benchmark results before I report the speedup": "bosskuai-performance-profiling",
    "compare the speed of these two libraries properly": "bosskuai-performance-profiling",
    "tolong semak benchmark ni betul ke tak": "bosskuai-performance-profiling",
    "two fixes already failed for the same bug, what now": "bosskuai-diagnose-loop",
    "dah dua kali fix tapi bug masih ada": "bosskuai-diagnose-loop",
    "test if this skill prompt actually makes the agent better, blind A/B": "bosskuai-eval-driven-agent-improvement",
    "does this rule in CLAUDE.md actually help or should we delete it": "bosskuai-eval-driven-agent-improvement",
    "run this overnight and keep a log of your decisions so I can review tomorrow": "bosskuai-autonomous-loops",
    "keep working until done while I sleep": "bosskuai-autonomous-loops",
    "I rebased the PR, is the old review still valid": "bosskuai-rigorous-code-review",
    "this PR is 3 months old, bring it up to date or close it": "bosskuai-github-workflow",
    "prove there is no race condition in the payment retry code": "bosskuai-formal-check",
    "model check this state machine": "bosskuai-formal-check",
    "which of our tests are useless": "bosskuai-test-audit",
    "audit the test suite for duplicate or low value tests": "bosskuai-test-audit",
    "test the Stripe webhook without live keys": "bosskuai-integration-testing",
    "keep the agents from making the same mistake again": "bosskuai-learn",
    "stop repeating this mistake, I told you twice": "bosskuai-learn",
    "catch me up on what you did": "bosskuai-handoff",
    "build two versions of this design and pick the best": "bosskuai-throwaway-prototype",
    "monitor production after deploy for errors": "bosskuai-canary-watch",
    "CI is too slow, find the critical path": "bosskuai-ci-cd-pipelines",
}

# Near misses: the prompt shares words with a new trigger but belongs to another skill, or to none.
NOT_FOR = {
    "break this long function into smaller ones": "bosskuai-codebase-analysis",
    "I made a typo, sorry, my mistake": "bosskuai-learn",
    "benchmark Claude against GPT on our coding tasks": "bosskuai-performance-profiling",
    "write a pytest for the parser": "bosskuai-test-audit",
    "a/b test the pricing page headline": "bosskuai-eval-driven-agent-improvement",
    "review the old contract with the vendor": "bosskuai-rigorous-code-review",
}

QUIET = (
    "thanks, that looks right", "ok good night", "yes please merge", "terima kasih",
    "which one is faster: KLIA Ekspres or Grab?", "is that number right? it is my bank balance",
    "the patient had too many tests this morning", "I told you twice: my name is Adam",
    "do not run this overnight", "I made the same mistake again cooking rice", "apa dah siap?",
    "where are we now in the budget meeting?", "good night, I'll read while I sleep",
)

# each always-on rule and what it must point to
RULES = {
    "Prove the safety fact": ["bosskuai-codebase-analysis"],
    "Never weaken a check": [],     # `bossku review-packet` lists gate edits
    "Attack the premise": ["bosskuai-diagnose-loop"],
    "Explain the number": ["bosskuai-performance-profiling", "bosskuai-eval-driven-agent-improvement"],
    "Reviews expire": ["bosskuai-rigorous-code-review"],
    "Log long runs": ["bosskuai-autonomous-loops"],
    "Keep the recipe": ["bosskuai-verify-recipe"],
}


def picks(prompt: str) -> list[str]:
    return [row["skill_id"] for row in pick_skills(prompt, root=ROOT)]


class ProofRuleTests(unittest.TestCase):
    def test_each_prompt_names_its_skill_first(self):
        for prompt, expected in PROMPTS.items():
            with self.subTest(prompt=prompt):
                self.assertEqual((picks(prompt) or [None])[0], expected)

    def test_near_misses_do_not_load_the_skill(self):
        for prompt, wrong in NOT_FOR.items():
            with self.subTest(prompt=prompt):
                self.assertNotIn(wrong, picks(prompt))

    def test_small_talk_stays_quiet(self):
        for prompt in QUIET:
            with self.subTest(prompt=prompt):
                self.assertEqual(picks(prompt), [])

    def test_every_rule_names_a_skill_and_a_prompt_proves_it_loads(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        section = text.split("## Proof rules (always on)", 1)[1].split("\n## ", 1)[0]
        rules = [line for line in section.splitlines() if line.startswith("- **")]
        self.assertEqual(len(rules), len(RULES))
        proven = set(PROMPTS.values())
        for rule, (title, skills) in zip(rules, RULES.items()):
            with self.subTest(rule=title):
                self.assertTrue(rule.startswith(f"- **{title}"), rule[:60])
                self.assertEqual(re.findall(r"`(bosskuai-[a-z0-9-]+)`", rule), skills)
                if not skills:
                    self.assertIn("`bossku review-packet`", rule)
                for sid in skills:
                    self.assertTrue((skill_folder(sid, ROOT) / "SKILL.md").is_file(), sid)
                    self.assertIn(sid, proven)

    def test_a_phrase_before_punctuation_still_matches(self):
        for text in (" is the review still valid? ", " the review still valid, or not ", " review still valid "):
            with self.subTest(text=text):
                self.assertTrue(_contains(text, "review still valid"))
        self.assertFalse(_contains(" review still validated ", "review still valid"))


class SkillTextTests(unittest.TestCase):
    """Skills are read by a model with tools, and most come from other people's repositories."""

    def test_no_hidden_direction_or_tag_characters(self):
        hidden = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]")
        self.assertTrue(hidden.search("a\u202eb"))
        for folder in ("skills", "library", "agents", "references"):
            for path in (ROOT / folder).rglob("*"):
                if path.suffix in {".md", ".txt", ".json", ".py", ".js", ".mjs", ".ts", ".sh"}:
                    text = path.read_text(encoding="utf-8", errors="replace")
                    self.assertIsNone(hidden.search(text), f"{path}: hidden character")

    def test_every_bossku_command_named_in_the_text_exists(self):
        cli = (ROOT / "bossku" / "cli.py").read_text(encoding="utf-8")
        commands = set(re.findall(r'add_parser\(\s*"([a-z-]+)"', cli))
        self.assertIn("review-packet", commands)
        files = [ROOT / "AGENTS.md", ROOT / "README.md"]
        for folder in ("skills", "library", "agents", "references"):
            files += (ROOT / folder).rglob("*.md")
        for path in files:
            text = path.read_text(encoding="utf-8", errors="replace")
            for name, sub in re.findall(r"`(?:python -m )?bossku ([a-z][a-z-]+)(?: ([a-z][a-z-]+))?", text):
                self.assertIn(name, commands, f"{path}: `bossku {name}`")
                if sub and name in {"skills", "hooks", "learn"}:
                    self.assertIn(sub, commands, f"{path}: `bossku {name} {sub}`")


if __name__ == "__main__":
    unittest.main()
