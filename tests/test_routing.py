import contextlib
import io
import json
import re
import runpy
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from bossku.index import (
    _derive_triggers,
    build_index,
    index_is_stale,
    index_path,
    load_index,
    singular,
    tokenize,
    variants,
    write_index,
)
from bossku.skills import (
    _parse_frontmatter,
    audit_skills,
    find_skill,
    overdue_packs,
    pack_stocktake,
    rank_skills,
    recommend_skill_stack,
    select_skill_stack,
    validate_skills,
)

ROOT = Path(__file__).resolve().parents[1]

ZERO_SHOT_CASES = [
    ("build a Laravel feature", "bosskuai-laravel-development"),
    ("fix a failing GitHub Action", "ci-triage"),
    ("deploy to my VPS", "bosskuai-vps-docker-deployment"),
    ("redesign a mobile screen", "bosskuai-ui-ux-design-to-code"),
    ("write Playwright tests", "e2e-testing"),
    ("debug a slow SQL query", "bosskuai-database-engineering"),
    ("set up Docker compose", "bosskuai-docker"),
    ("review a PR", "bosskuai-rigorous-code-review"),
    ("write marketing copy", "copywriting"),
    ("plan a new SaaS", "bosskuai-product-strategy"),
    ("CI GitHub Actions merah, tolong fix", "ci-triage"),
    ("deploy to my VPS guna ssh dan git pull", "bosskuai-vps-docker-deployment"),
    ("run the tests in docker", "bosskuai-docker"),
    ("test login page in Edge browser", "bosskuai-browser-automation"),
    ("orchestrate this with codex and claude workers", "dev-orchestrator"),
    ("mobile screen redesign", "bosskuai-ui-ux-design-to-code"),
    ("plan a new product", "bosskuai-product-strategy"),
    ("plan a new MVP", "bosskuai-product-strategy"),
    ("review a diff", "bosskuai-rigorous-code-review"),
    ("review a pull request", "bosskuai-rigorous-code-review"),
    ("orchestrate", "dev-orchestrator"),
    ("codex and claude workers", "dev-orchestrator"),
    ("fan out the implementation", "dev-orchestrator"),
    ("fan out workers", "dev-orchestrator"),
    ("fan out agents", "dev-orchestrator"),
    ("add a Laravel feature test", "bosskuai-laravel-tdd"),
    ("build a Laravel feature test", "bosskuai-laravel-tdd"),
    ("orca workers", "dev-orchestrator"),
    ("build a Laravel checkout flow", "bosskuai-laravel-development"),
    ("GitHub Actions gagal", "ci-triage"),
    ("CI pipeline rosak", "ci-triage"),
    ("tolong fix CI", "ci-triage"),
    ("git pull", "bosskuai-github-workflow"),
    ("add a pricing component on the web", "21st-ui"),
    ("add a hero component", "21st-ui"),
    ("add a navbar component", "21st-ui"),
    ("add a testimonial component", "21st-ui"),
    ("generate an image mockup of a mobile screen", "imagegen-frontend-mobile"),
    ("plan SaaS subscription billing", "bosskuai-saas-billing-ops"),
    ("babysit open PRs until merge readiness", "pr-review-triage"),
    ("git worktree for this feature branch", "using-git-worktrees"),
    ("plan a new SaaS subscription billing system", "bosskuai-product-strategy"),
    ("redesign a mobile screen as an image mockup", "imagegen-frontend-mobile"),
    ("review the pull request", "bosskuai-rigorous-code-review"),
    ("review an open PR", "bosskuai-rigorous-code-review"),
    ("is my PR ready to merge", "bosskuai-pr-check"),
    ("build and test a Laravel feature", "bosskuai-laravel-development"),
    ("write Laravel tests in Docker", "bosskuai-docker"),
    ("add a native mobile navbar component", "bosskuai-expo-react-native"),
    ("debug a broken feature", "bosskuai-diagnose-loop"),
    ("write tests before implementation", "bosskuai-tdd-loop"),
    ("audit this UI for AI slop before we ship", "antislop"),
    ("build an Awwwards portfolio", "bosskuai-taste"),
    ("split independent work across subagents", "bosskuai-subagent-delegation"),
    ("consolidate learned skills", "bosskuai-learn"),
    ("build a mobile screen", "hallmark"),
    ("plan a new B2B SaaS for dentists", "bosskuai-product-strategy"),
]

# Representative routing contract. Each case lists every skill that is a defensible
# answer, so genuine overlaps (tdd-loop vs test-driven-development) are not scored
# as failures. Floors are set below measured accuracy to catch regressions, not drift.
ROUTING_CASES = [
    ("the login endpoint returns 500 intermittently", {"bosskuai-diagnose-loop", "systematic-debugging"}),
    ("write tests before implementing the payment flow", {"bosskuai-tdd-loop", "test-driven-development"}),
    ("design the database schema for multi-tenant orders", {"bosskuai-database-engineering"}),
    ("our AWS bill doubled last month", {"bosskuai-cost-optimization"}),
    ("set up docker compose for this project", {"bosskuai-docker"}),
    ("add scroll animations with GSAP", {"bosskuai-gsap-animation"}),
    ("the CI pipeline is failing on main", {"ci-triage"}),
    ("check for prompt injection in our agent tools", {"bosskuai-prompt-injection-defense"}),
    ("what model should I use for this task", {"bosskuai-ai-model-selection"}),
    ("deploy to a VPS with docker", {"bosskuai-vps-docker-deployment"}),
    ("run an A/B test on the pricing page", {"ab-testing"}),
    ("design a REST API for the orders service", {"bosskuai-api-design"}),
    ("we had an outage last night, write the postmortem", {"bosskuai-incident-response"}),
    ("make the app faster, it's slow on load", {"bosskuai-performance-profiling"}),
    ("secure our Laravel app", {"bosskuai-laravel-security"}),
    ("brainstorm ideas for a new feature", {"brainstorming"}),
    ("translate the app into Malay and Chinese", {"bosskuai-i18n-l10n"}),
    ("is this PDPA compliant", {"bosskuai-malaysia-pdpa-privacy"}),
    ("convert this pdf into markdown", {"markitdown"}),
    ("forecast our runway and burn rate", {"bosskuai-financial-modeling"}),
    ("stop the agent from running rm -rf", {"dcg"}),
    ("our users are churning, what do we do", {"churn-prevention"}),
    ("build a three.js hero with a rotating model", {"bosskuai-3d-web-development"}),
    ("git worktree for this feature branch", {"using-git-worktrees"}),
    ("write release notes for v2", {"draft-release-notes"}),
    ("review this animation for craft issues", {"review-animations"}),
    ("what should I use for toasts", {"pick-ui-library"}),
    ("scrolltrigger pinned section with gsap", {"bosskuai-gsap-animation"}),
    # 2026-10-30: spend questions stay on cost optimization, and payback questions split by who owns them.
    ("is the cloud spend worth the money", {"bosskuai-cost-optimization"}),
    ("is the aws spend worth the money", {"bosskuai-cost-optimization"}),
    ("is the hosting bill worth the money", {"bosskuai-cost-optimization"}),
    ("is our database cost worth the money", {"bosskuai-cost-optimization"}),
    ("what is the payback period for this feature", {"bosskuai-product-strategy"}),
    ("what is our CAC payback period", {"bosskuai-paid-acquisition-monetization"}),
    ("payback period for paid acquisition", {"bosskuai-paid-acquisition-monetization"}),
    ("does this change achieve its objective and goal", {"bosskuai-rigorous-code-review"}),
    ("what is the payback period on our meta ads spend", {"ads", "bosskuai-paid-acquisition-monetization"}),
    # v2.1.0 additions: i-have-adhd, emil additions, curated ECC subset
    ("i have adhd, give me the answer action first", {"i-have-adhd"}),
    ("write pytest fixtures for the parser module", {"python-testing"}),
    ("our mariadb replica lag keeps growing", {"mysql-patterns", "bosskuai-database-engineering"}),
    ("plan a zero downtime column rename migration", {"database-migrations", "bosskuai-database-engineering"}),
    ("build an mcp server that exposes our api as tools", {"mcp-server-patterns"}),
    ("audit this form for wcag 2.2 keyboard and contrast", {"accessibility", "bosskuai-ui-ux-design-to-code"}),
    ("write an adr for choosing postgres over mongo", {"architecture-decision-records", "bosskuai-tech-lead"}),
    ("the sonner toast appears behind the modal", {"ask-sonner"}),
    ("swift 6 data race inside my actor", {"write-swift"}),
    ("animate the bottom sheet in expo with reanimated", {"animate-expo", "bosskuai-expo-react-native"}),
    ("pinia store and vue router setup for a vue 3 app", {"vue-patterns", "bosskuai-nuxt-development"}),
    ("add retries with a circuit breaker to the payment client", {"error-handling"}),
    ("de-flake our playwright e2e suite in ci", {"e2e-testing", "bosskuai-browser-automation", "bosskuai-qa-automation-strategy"}),
    ("remove generic AI slop from this responsive landing page", {"antislop", "antislop-ui", "bosskuai-taste", "taste-skill", "hallmark"}),
    ("rewrite this copy without em dashes fake claims or chatbot filler", {"antislop-copywriting", "copywriting", "copy-editing"}),
    ("clean obvious AI comments without changing the code", {"antislop-code"}),
    ("audit keyboard focus contrast and missing UI states", {"accessibility", "bosskuai-ui-ux-design-to-code"}),
    ("fix mobile overflow responsive reflow and small tap targets", {"antislop-layoutmobile", "accessibility", "bosskuai-ui-ux-design-to-code"}),
    ("use Headroom to compress this huge tool output and retrieve the original", {"bosskuai-headroom"}),
    ("extract tables from this PDF to JSON with opendataloader-pdf", {"odl-pdf"}),
    ("OCR this scanned PDF with ODL and verify the extracted text", {"odl-pdf"}),
    ("build a PDF RAG pipeline with page and bounding box citations", {"odl-pdf"}),
    ("don't hallucinate, cite a source for every claim in this report", {"bosskuai-grounding", "bosskuai-deep-research"}),
]

NEW_SKILL_ROUTING_CASES = ROUTING_CASES[-9:]

# 2026-09-26 skill review: requests each lane found routed to the wrong skill.
REVIEW_ROUTING_CASES = [
    ("add a frame animation to the loading spinner", {"animate"}),
    ("micro-interactions for the settings page", {"animate"}),
    ("hover animation on cards", {"animate"}),
    ("improve INP on my next.js app", {"bosskuai-web-performance"}),
    ("toast notifications in react", {"ask-sonner"}),
    ("write a discovery call script for my B2B SaaS", {"sales-enablement"}),
    ("weekly pipeline review of my deals", {"bosskuai-sales-strategy"}),
    ("follow-up cadence after a demo", {"bosskuai-sales-strategy"}),
    ("set up cold email deliverability SPF DKIM DMARC", {"bosskuai-lead-intelligence"}),
    ("SAFE vs priced round and cap table dilution", {"bosskuai-investor-prep"}),
    ("build a lead list of dental clinics in Kuala Lumpur", {"prospecting"}),
    ("check for sql injection in this code", {"bosskuai-cybersecurity-risk"}),
    ("find loopholes and security gaps in this checkout feature", {"bosskuai-security-gate"}),
    ("are any of our dependencies hit by the latest cve", {"bosskuai-security-gate"}),
    ("dockerize my node app", {"bosskuai-docker"}),
    ("nuxt 4 data fetching", {"bosskuai-nuxt-development"}),
    ("dependency injection in laravel", {"bosskuai-laravel-development"}),
    ("expo sdk upgrade", {"bosskuai-expo-react-native"}),
    ("improve our SEO", {"seo-audit"}),
    ("run Google Ads for our app", {"ads"}),
    ("answer engine optimization for our docs", {"ai-seo"}),
    ("product hunt launch plan", {"launch"}),
    ("write landing page copy for our SaaS", {"copywriting"}),
    ("do a competitive analysis of our top 3 competitors", {"competitor-profiling"}),
    ("do a pr review of #123", {"bosskuai-rigorous-code-review"}),
    ("review this docs pr that adds a mistakes backlog for our agents", {"bosskuai-rigorous-code-review"}),
    ("does this change achieve its goal or only describe it", {"bosskuai-rigorous-code-review"}),
    ("is this feature worth building", {"bosskuai-product-strategy"}),
    ("we already built it, what is the roi and how can it improve", {"bosskuai-product-strategy"}),
    ("analyze this requirement, what is the objective and is it worth the time", {"bosskuai-product-strategy"}),
    ("what was the roi of the search feature", {"bosskuai-product-strategy"}),
    ("do an roi review of the checkout feature", {"bosskuai-product-strategy"}),
    ("write the objective and goal section for the PR template", {"bosskuai-rigorous-code-review", "bosskuai-pr-check"}),
    ("address the review comments on my PR", {"receiving-code-review"}),
    ("the checkout page is broken", {"bosskuai-diagnose-loop"}),
    ("use tdd to add a discount feature", {"bosskuai-tdd-loop"}),
    ("shorter answers please", {"bosskuai-token-saver"}),
    ("audit this UI for AI slop before we ship", {"antislop"}),
    ("build an admin dashboard for our product", {"bosskuai-ui-ux-design-to-code"}),
    ("turn this Figma screenshot into React code", {"bosskuai-ui-ux-design-to-code"}),
    ("generate a brand kit and logo system", {"brandkit"}),
]

# Each query must keep the named skill out of both the top 3 and the recommended stack.
REVIEW_EXCLUSION_CASES = [
    ("make this project open source", "open-source"),
    ("deploy my app to the cloud", "cloud"),
    ("design the schema for a multi-tenant postgres app", "schema"),
    ("build a 3d world landing page with react three fiber", "scroll-world"),
    ("is it worth refactoring this module", "bosskuai-product-strategy"),
    ("how can it improve the slow checkout query", "bosskuai-product-strategy"),
    ("analyse the requirement in the spec and map it to the endpoints", "bosskuai-product-strategy"),
    ("analyze the requirement and write the failing tests for the payment flow", "bosskuai-product-strategy"),
    ("does this change achieve its objective and goal", "bosskuai-product-strategy"),
    ("does this change achieve its goal or only describe it", "bosskuai-product-strategy"),
    ("the roi chart on the dashboard is broken, fix it", "bosskuai-product-strategy"),
    ("the roi of our dashboard chart is wrong, fix it", "bosskuai-product-strategy"),
    ("roi did not load on the dashboard, fix it", "bosskuai-product-strategy"),
    ("the return on investment calculator is broken, fix it", "bosskuai-product-strategy"),
]


class TokenizerTests(unittest.TestCase):
    def test_slash_separated_terms_do_not_glue(self):
        # `Three.js/React` must not become one token, or a `three.js` query misses it.
        tokens = tokenize("Three.js/React Three Fiber")
        self.assertIn("three.js", tokens)
        self.assertIn("react", tokens)

    def test_dotted_token_also_yields_parts(self):
        self.assertIn("three", tokenize("three.js"))

    def test_singular_keeps_short_and_ss_words(self):
        self.assertEqual(singular("aws"), "aws")
        self.assertEqual(singular("css"), "css")
        self.assertEqual(singular("emails"), "email")

    def test_variants_reach_verb_forms(self):
        self.assertIn("churn", variants("churning"))
        self.assertIn("translate", variants("translation"))


class FrontmatterTests(unittest.TestCase):
    def test_block_scalar_with_chomping_indicator(self):
        # `>-` previously parsed as the literal string ">-", wiping the description.
        text = "---\nname: x\ndescription: >-\n  hello\n  world\n---\nbody\n"
        self.assertEqual(_parse_frontmatter(text)["description"], "hello world")

    def test_double_quoted_scalar_unescapes_like_yaml(self):
        # Hosts read `\"` as a quote; stripping only the outer quotes left the
        # backslashes in and garbled every phrase derived from the description.
        text = '---\nname: x\ndescription: "Triggers: \\"build a community,\\" \\"grow it\\""\n---\n'
        self.assertEqual(
            _parse_frontmatter(text)["description"],
            'Triggers: "build a community," "grow it"',
        )

    def test_triple_dash_inside_value_does_not_close_frontmatter(self):
        text = '---\nname: x\ndescription: "a --- b"\nlicense: MIT\n---\nbody\n'
        front = _parse_frontmatter(text)
        self.assertEqual(front["license"], "MIT")

    def test_every_shipped_skill_has_a_real_description(self):
        index = load_index(ROOT) or build_index(ROOT)
        for sid, entry in index["skills"].items():
            with self.subTest(skill=sid):
                self.assertGreater(len(entry["description"]), 20, f"{sid} description did not parse")

    def test_index_descriptions_preserve_routing_boundaries(self):
        index = build_index(ROOT)["skills"]
        for sid in ("unslop", "imagegen-frontend-mobile", "animate", "animate-expo", "accessibility"):
            with self.subTest(skill=sid):
                entry = index[sid]
                source = (ROOT / entry["path"]).read_text(encoding="utf-8")
                self.assertEqual(entry["description"], _parse_frontmatter(source)["description"])


class IndexTests(unittest.TestCase):
    def test_index_committed_and_fresh(self):
        self.assertTrue(index_path(ROOT).is_file(), "run `bossku skills index`")
        self.assertFalse(index_is_stale(ROOT), "skill-index.json is stale; run `bossku skills index`")

    def test_index_covers_every_skill_with_a_known_role(self):
        index = load_index(ROOT)
        self.assertEqual(index["count"], len(index["skills"]))
        for sid, entry in index["skills"].items():
            with self.subTest(skill=sid):
                self.assertIn(entry["model_role"], ("planner", "coder", "reviewer", "researcher"))
                self.assertTrue(entry["triggers"])

    def test_derived_phrases_keep_quoted_examples_whole(self):
        # Splitting the clause used to shred `"A/B test,"` into `the user mentions "a`
        # and `b test`; `whenever` matched as `when` and left `ever ...` fragments.
        _, phrases = _derive_triggers(
            "x",
            'Use when the user mentions "A/B test," "isn\'t converting," or wants to '
            "measure which performs better, or improve it. "
            "Use this whenever someone is losing subscribers.",
        )
        self.assertEqual(
            phrases,
            ["a/b test", "isn't converting", "measure which performs better", "losing subscribers"],
        )

    def test_shipped_phrases_are_clean(self):
        index = build_index(ROOT)["skills"]
        bad = [
            (sid, phrase)
            for sid, entry in index.items()
            for phrase in entry["phrases"]
            if len(phrase.split()) < 2
            or re.search(r"(?<!\w)['\"“”‘’]|['\"“”‘’](?!\w)", phrase)
            or phrase.startswith("the user")
        ]
        self.assertEqual(bad, [])

    def test_write_index_is_deterministic(self):
        first = json.dumps(build_index(ROOT), sort_keys=True)
        second = json.dumps(build_index(ROOT), sort_keys=True)
        self.assertEqual(first, second)


class RoutingTests(unittest.TestCase):
    def test_zero_shot_audit_routes(self):
        data = load_index(ROOT)
        for prompt, expected in ZERO_SHOT_CASES:
            with self.subTest(prompt=prompt):
                selection = select_skill_stack(prompt, ROOT, data=data)
                self.assertEqual(selection["primary"], expected)

    def test_audit_near_matches_stay_out_of_the_selected_stack(self):
        data = load_index(ROOT)
        cases = [
            ("redesign a mobile screen", "imagegen-frontend-mobile"),
            ("plan a new SaaS", "bosskuai-saas-billing-ops"),
            ("review a PR", "pr-review-triage"),
            ("deploy to my VPS guna ssh dan git pull", "using-git-worktrees"),
            ("git pull", "using-git-worktrees"),
            ("orchestrate this with codex and claude workers", "bosskuai-claude-devfleet"),
            ("add a native mobile navbar component", "21st-ui"),
            ("add a pricing component on the web", "site-architecture"),
            ("fan out the API requests in parallel with Promise.all", "dev-orchestrator"),
            ("fan out the API requests in parallel with Promise.all", "dispatching-parallel-agents"),
            ("fan out notifications to subscribers", "dev-orchestrator"),
            ("design a fan out architecture for kafka", "dev-orchestrator"),
            ("add a Laravel feature test", "bosskuai-laravel-development"),
        ]
        for prompt, excluded in cases:
            with self.subTest(prompt=prompt):
                selection = select_skill_stack(prompt, ROOT, data=data)
                self.assertNotIn(excluded, {row["skill_id"] for row in selection["selected"]})

    def test_multi_concern_prompt_recommends_complementary_stack(self):
        stack = {
            sid
            for sid, _ in recommend_skill_stack(
                "design a responsive landing page, fix mobile overflow and keyboard focus, "
                "and remove generic AI UI",
                ROOT,
                limit=8,
            )
        }
        self.assertIn("antislop-ui", stack)
        self.assertIn("antislop-layoutmobile", stack)
        self.assertIn("accessibility", stack)

    def test_new_skill_routes_reach_an_expected_skill_in_top_three(self):
        misses = []
        for query, expected in NEW_SKILL_ROUTING_CASES:
            ranked = {sid for sid, _ in rank_skills(query, ROOT, limit=3)}
            if not ranked & expected:
                misses.append(query)
        self.assertEqual(misses, [])

    def test_top1_accuracy_floor(self):
        misses = [q for q, expected in ROUTING_CASES if find_skill(q, ROOT)[0] not in expected]
        accuracy = 1 - len(misses) / len(ROUTING_CASES)
        self.assertGreaterEqual(accuracy, 0.80, f"top-1 routing regressed; missed: {misses}")

    def test_top3_recall_floor(self):
        hits = 0
        for q, expected in ROUTING_CASES:
            if {sid for sid, _ in rank_skills(q, ROOT, limit=3)} & expected:
                hits += 1
        self.assertGreaterEqual(hits / len(ROUTING_CASES), 0.88, "top-3 recall regressed")

    def test_incidental_word_does_not_hijack_routing(self):
        # "design tokens" must not route to token-saver just because it says "token".
        top = [sid for sid, _ in rank_skills("add dark mode to the design tokens", ROOT, limit=3)]
        self.assertIn("bosskuai-design-systems", top)

    def test_generic_document_conversion_stays_with_markitdown(self):
        self.assertEqual(find_skill("convert this DOCX or PDF to markdown", ROOT)[0], "markitdown")
        stack = {
            sid
            for sid, _ in recommend_skill_stack(
                "convert this DOCX or PDF to markdown",
                ROOT,
            )
        }
        self.assertNotIn("odl-pdf", stack)

    def test_unrelated_pdf_operations_do_not_route_to_odl(self):
        top = {sid for sid, _ in rank_skills("merge split and rotate these PDF pages", ROOT, limit=3)}
        self.assertNotIn("odl-pdf", top)

    def test_review_misroutes_stay_fixed(self):
        misses = [
            (q, find_skill(q, ROOT)[0])
            for q, expected in REVIEW_ROUTING_CASES
            if find_skill(q, ROOT)[0] not in expected
        ]
        self.assertEqual(misses, [])

    def test_wrong_skills_stay_out_of_the_stack(self):
        leaks = []
        for query, banned in REVIEW_EXCLUSION_CASES:
            surfaced = {s for s, _ in rank_skills(query, ROOT, limit=3)}
            surfaced |= {s for s, _ in recommend_skill_stack(query, ROOT)}
            if banned in surfaced:
                leaks.append((query, banned))
        self.assertEqual(leaks, [])

    def test_stack_holds_one_design_direction_skill(self):
        # Direction skills disagree on dials, fake data, and logo walls; stacking them conflicts.
        stack = {
            sid
            for sid, _ in recommend_skill_stack(
                "make this landing page not look AI generated, bold and editorial", ROOT, limit=8
            )
        }
        directions = {"bosskuai-taste", "taste-skill", "hallmark", "soft-skill", "minimalist-skill", "brutalist-skill"}
        self.assertLessEqual(len(stack & directions), 1, stack)

    def test_hyphenated_query_matches_spaced_trigger(self):
        # Users write "founder-led"; the curated trigger says "founder led".
        self.assertEqual(
            find_skill("founder-led sales playbook for my first 10 customers", ROOT)[0],
            "bosskuai-sales-strategy",
        )

    def test_user_invoked_skills_are_flagged(self):
        # Claude Code refuses model calls to disable-model-invocation skills, so the
        # router must say they are slash commands instead of sending the model there.
        skills = build_index(ROOT)["skills"]
        for sid in ("review-animations", "pick-ui-library", "prototype", "i-have-adhd"):
            self.assertTrue(skills[sid].get("user_invoked"), sid)
        self.assertNotIn("user_invoked", skills["animate"])

    def test_unmatched_query_falls_back_without_crashing(self):
        sid, score = find_skill("zzzz qqqq vvvv", ROOT)
        self.assertTrue(sid)
        self.assertEqual(score, 0.0)


class PluginListingTests(unittest.TestCase):
    def test_plugins_list_skills_folder_which_holds_exactly_the_full_profile(self):
        # Claude Code, Cursor and Codex plugins list every folder in skills/, so library-only skills and anything
        # no profile installs (x402) must live elsewhere.
        from bossku.skills import NOT_INSTALLED, _profile_skills, load_library_only

        for manifest in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", ".codex-plugin/plugin.json"):
            with self.subTest(manifest=manifest):
                self.assertEqual(json.loads((ROOT / manifest).read_text(encoding="utf-8"))["skills"], "./skills/")
        in_skills = {p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md")}
        self.assertEqual(in_skills, set(_profile_skills("full", ROOT)))
        self.assertFalse(in_skills & load_library_only(ROOT))
        self.assertFalse(in_skills & NOT_INSTALLED)
        self.assertEqual({p.parent.name for p in (ROOT / "library").glob("*/SKILL.md")}, set(load_library_only(ROOT)))


class StocktakeTests(unittest.TestCase):
    def test_every_vendored_pack_has_provenance(self):
        for row in pack_stocktake(ROOT):
            with self.subTest(pack=row["pack"]):
                self.assertTrue(row["upstream"], f"{row['pack']} missing upstream")
                self.assertTrue(row["last_synced"], f"{row['pack']} missing last_synced")

    def test_nothing_overdue_today(self):
        self.assertEqual(overdue_packs(ROOT), [])

    def test_packs_go_overdue_past_the_window(self):
        # Time-travel rather than trust the happy path: every pack must age out.
        rows = pack_stocktake(ROOT)
        window = rows[0]["review_days"]
        newest = max(date.fromisoformat(r["last_synced"]) for r in rows)
        future = newest + timedelta(days=window + 1)
        self.assertEqual(len(overdue_packs(ROOT, today=future)), len(rows))

    def test_adapted_sources_are_aged_like_packs(self):
        # ECC wrappers and agency-agents rewrites are first-party, so no re-vendor refreshes them.
        rows = {r["pack"]: r for r in pack_stocktake(ROOT) if r.get("kind") == "adapted"}
        for group in ("ecc-wrappers", "ecc-methods", "agency-agents", "mattpocock-skills", "greptile"):
            with self.subTest(group=group):
                self.assertIn(group, rows)
                self.assertTrue(rows[group]["upstream"] and rows[group]["last_synced"])
                self.assertGreater(rows[group]["skills"], 0)
        self.assertGreaterEqual(rows["ecc-wrappers"]["skills"], 150)
        self.assertEqual(rows["greptile"]["skills"], 2)

    def test_missing_sync_date_counts_as_overdue(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "skills").mkdir()
            (base / "skills" / "vendored.json").write_text(
                json.dumps({"packs": {"ghost": ["a"]}, "skills": {}, "provenance": {}}),
                encoding="utf-8",
            )
            self.assertEqual(overdue_packs(base), ["ghost"])


class SkillAuditTests(unittest.TestCase):
    def test_audit_quantifies_context_and_integrity(self):
        report = audit_skills(ROOT)
        self.assertEqual(report["skill_count"], len(report["skills_by_pack"]["all"]))
        self.assertGreater(report["approx_description_tokens"], 0)
        self.assertIn("description_chars", report)
        self.assertIn("descriptions_over_300_chars", report)
        self.assertIn("bodies_over_500_words", report)
        self.assertEqual(report["custom_broken_relative_links"], [])

    def test_design_router_description_stays_compact(self):
        report = audit_skills(ROOT)
        self.assertNotIn("bosskuai-taste", report["descriptions_over_300_chars"])

    def test_custom_descriptions_have_a_bounded_context_cost(self):
        report = audit_skills(ROOT)
        # Reserve room for the newly listed dev-orchestrator description.
        self.assertLessEqual(report["custom_description_chars"], 25100)
        self.assertEqual(report["custom_descriptions_over_300_chars"], [])


class DevOrchestratorTests(unittest.TestCase):
    skill_dir = ROOT / "skills" / "dev-orchestrator"

    def quota_output(self, records):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            sessions = home / ".codex" / "sessions"
            sessions.mkdir(parents=True)
            (sessions / "session.jsonl").write_text(
                "\n".join(json.dumps(record) for record in records), encoding="utf-8",
            )
            output = io.StringIO()
            with patch.object(Path, "home", return_value=home), contextlib.redirect_stdout(output):
                runpy.run_path(str(self.skill_dir / "codex_quota.py"), run_name="__main__")
            return output.getvalue()

    def test_quota_ignores_unusable_json_records(self):
        invalid_windows = [
            {"window_minutes": 300, "used_percent": 50},
            {"resets_at": 0, "window_minutes": None, "used_percent": None},
            {"resets_at": 0, "window_minutes": 300, "used_percent": "50"},
            {"resets_at": 0, "window_minutes": 300, "used_percent": float("inf")},
        ]
        for record in (["rate_limits"], {"payload": None}, {"payload": {"rate_limits": []}},
                       *({"payload": {"rate_limits": {"primary": window}}} for window in invalid_windows)):
            with self.subTest(record=record):
                self.assertIn("no usage data yet", self.quota_output([record]))

    def test_quota_keeps_valid_usage_when_later_fields_are_missing(self):
        records = [
            {"payload": {"rate_limits": {
                "primary": None,
                "secondary": {"resets_at": 0, "window_minutes": 10080, "used_percent": 17},
                "plan_type": "test\nforged advice",
                "rate_limit_reached_type": None,
            }}},
            {"payload": {"rate_limits": {"secondary": {"used_percent": None}}}},
        ]
        output = self.quota_output(records)
        self.assertIn("codex secondary: 17% used of 168h window", output)
        self.assertNotIn("codex primary:", output)
        self.assertNotIn("forged advice", output)

    def test_quota_retries_an_older_file_when_the_newest_disappears(self):
        latest_usage = runpy.run_path(str(self.skill_dir / "codex_quota.py"))["latest_usage"]
        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp)
            available = sessions / "available.jsonl"
            available.write_text(json.dumps({"payload": {"rate_limits": {
                "plan_type": "test", "rate_limit_reached_type": "weekly",
            }}}), encoding="utf-8")
            gone = sessions / "gone.jsonl"
            gone.touch()
            with patch.object(Path, "open", autospec=True, side_effect=[
                FileNotFoundError(gone), io.StringIO(available.read_text(encoding="utf-8")),
            ]) as opened:
                self.assertEqual(latest_usage(sessions), ["plan: test | limit hit: weekly"])
            self.assertEqual([call.args[0] for call in opened.call_args_list], [gone, available])

    def test_worker_flow_has_size_and_approval_gates(self):
        skill = (self.skill_dir / "SKILL.md").read_text(encoding="utf-8")
        flow = skill.split("## Flow\n", 1)[1].split("## Quota guard", 1)[0]
        self.assertRegex(flow, r"Trivial or small work.*inline")
        self.assertRegex(flow, r"new behavio[u]?r across 3\+ files")
        self.assertRegex(flow, r"large work use orchestration")
        self.assertRegex(flow, r"approval of the one-page brief before")
        self.assertIn("Quick jobs batched within an orchestrated run", skill)


class ValidatorTests(unittest.TestCase):
    def _skill(self, base: Path, name: str, frontmatter: str) -> None:
        d = base / "skills" / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\n{frontmatter}\n---\n\n# {name}\n", encoding="utf-8")

    def _repo(self, tmp: str) -> Path:
        base = Path(tmp)
        (base / "skills").mkdir()
        (base / "skills" / "aliases.json").write_text('{"aliases": {}}', encoding="utf-8")
        (base / "skills" / "vendored.json").write_text('{"packs": {}, "skills": {}}', encoding="utf-8")
        return base

    def test_flags_unknown_key_and_missing_description(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = self._repo(tmp)
            self._skill(base, "bad-one", "name: bad-one\ndescription: " + "x" * 60 + "\ntools: Read")
            self._skill(base, "bad-two", "name: bad-two")
            errors = " ".join(validate_skills(base))
            self.assertIn("unknown frontmatter key", errors)
            self.assertIn("missing description", errors)

    def test_flags_oversized_description(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = self._repo(tmp)
            self._skill(base, "huge", f'name: huge\ndescription: "{"x" * 1400}"')
            self.assertIn("too long", " ".join(validate_skills(base)))

    def test_flags_broken_custom_relative_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = self._repo(tmp)
            self._skill(
                base,
                "broken-link",
                "name: broken-link\ndescription: Use when testing a broken relative reference.",
            )
            skill = base / "skills" / "broken-link" / "SKILL.md"
            skill.write_text(
                skill.read_text(encoding="utf-8") + "\n[missing](references/nope.md)\n",
                encoding="utf-8",
            )
            self.assertIn("broken relative link", " ".join(validate_skills(base)))

    def test_flags_a_name_that_does_not_match_its_folder(self):
        # The Agent Skills spec, Cursor and OpenCode require name == folder; Claude Code lists the skill by name.
        with tempfile.TemporaryDirectory() as tmp:
            base = self._repo(tmp)
            desc = "description: Use when testing that a skill name matches the folder it lives in."
            self._skill(base, "soft-skill", f"name: high-end-visual-design\n{desc}")
            self._skill(base, "loop-step", f"name: loop-step\n{desc}\nuser_invocable: true")
            self._skill(base, "loop-next", f"name: loop-next\n{desc}\nuser-invocable: true")
            errors = validate_skills(base)
            self.assertTrue(any("soft-skill/SKILL.md name" in e and "must match its folder" in e for e in errors), errors)
            self.assertTrue(any("loop-step/SKILL.md unknown frontmatter key(s): user_invocable" in e for e in errors), errors)
            self.assertFalse([e for e in errors if "loop-next/" in e], errors)

    def test_flags_blanket_shell_and_catch_all_cli_grants(self):
        # allowed-tools runs with no permission prompt, so `Bash` or `Bash(git:*)` would skip the push/merge pause.
        with tempfile.TemporaryDirectory() as tmp:
            base = self._repo(tmp)
            desc = "description: Use when testing which tool grants a skill may pre-approve."
            self._skill(base, "blanket", f"name: blanket\n{desc}\nallowed-tools: Read, Bash, Edit")
            self._skill(base, "catch-all", f"name: catch-all\n{desc}\nallowed-tools: Bash(gh:*) Bash(git *)")
            self._skill(base, "scoped", f"name: scoped\n{desc}\nallowed-tools: Bash(gh pr view:*) Bash(git status:*) "
                                        "Bash(browser-use:*) Read")
            errors = validate_skills(base)
            self.assertTrue(any("blanket/SKILL.md" in e and "`Bash`" in e for e in errors), errors)
            self.assertTrue(any("catch-all/SKILL.md" in e and "Bash(gh:*)" in e for e in errors), errors)
            self.assertTrue(any("catch-all/SKILL.md" in e and "Bash(git *)" in e for e in errors), errors)
            self.assertFalse([e for e in errors if "scoped/" in e], errors)

    def test_flags_raw_api_and_push_merge_publish_grants(self):
        # `gh api` can merge a PR or force-move a branch in one call; a push or publish grant pre-approves the act itself.
        with tempfile.TemporaryDirectory() as tmp:
            base = self._repo(tmp)
            desc = "description: Use when testing which tool grants a skill may pre-approve."
            self._skill(base, "api", f"name: api\n{desc}\nallowed-tools: Bash(gh api:*) Bash(glab api repos/:*)")
            self._skill(base, "acts", f"name: acts\n{desc}\nallowed-tools: Bash(git push:*) Bash(npm publish *) "
                                      "Bash(gh pr merge:*) Bash(kubectl delete:*)")
            self._skill(base, "reads", f"name: reads\n{desc}\nallowed-tools: Bash(gh pr view:*) Bash(gh repo view:*) "
                                       "Bash(p4 client -o:*) Bash(git push-docs:*)")
            errors = validate_skills(base)
            for grant in ("Bash(gh api:*)", "Bash(glab api repos/:*)"):
                self.assertTrue(any("api/SKILL.md" in e and grant in e for e in errors), (grant, errors))
            for grant in ("Bash(git push:*)", "Bash(npm publish *)", "Bash(gh pr merge:*)", "Bash(kubectl delete:*)"):
                self.assertTrue(any("acts/SKILL.md" in e and grant in e for e in errors), (grant, errors))
            self.assertFalse([e for e in errors if "reads/" in e], errors)

    def test_flags_unquoted_colon_in_description(self):
        # Hosts' YAML parsers reject `: ` in a plain value and drop the description.
        with tempfile.TemporaryDirectory() as tmp:
            base = self._repo(tmp)
            self._skill(base, "colon", "name: colon\ndescription: Use this for research: lists, notes, and more words")
            self.assertIn("needs quotes", " ".join(validate_skills(base)))
            quoted = base / "skills" / "colon" / "SKILL.md"
            quoted.write_text(
                '---\nname: colon\ndescription: "Use this for research: lists, notes, and more words"\n---\n',
                encoding="utf-8",
            )
            self.assertEqual(validate_skills(base), [])

    def test_accepts_a_well_formed_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = self._repo(tmp)
            self._skill(base, "good", "name: good\ndescription: " + "a real description " * 4)
            self.assertEqual(validate_skills(base), [])


CYPRESS_ROUTING_CASES = [
    ("write cypress e2e tests for the checkout flow", {"bosskuai-cypress"}),
    ("set up cypress component testing for our React app", {"bosskuai-cypress"}),
    ("fix flaky cypress tests in CI", {"bosskuai-cypress"}),
    ("migrate our playwright tests to cypress", {"bosskuai-cypress"}),
    ("explain what this cypress test does", {"bosskuai-cypress"}),
    ("write playwright e2e tests for the checkout flow", {"e2e-testing"}),
    ("de-flake our playwright e2e suite in ci", {"e2e-testing"}),
    ("write jest tests for the parser", {"bosskuai-tdd-loop", "test-driven-development"}),
    ("write tests for this file", {"bosskuai-tdd-loop", "test-driven-development"}),
    ("add tests for the login form", {"bosskuai-product-verification", "accessibility"}),
]


class CypressRoutingTests(unittest.TestCase):
    def test_cypress_requests_reach_the_cypress_skill_and_other_test_requests_do_not(self):
        misses = []
        for query, expected in CYPRESS_ROUTING_CASES:
            ranked = [sid for sid, _ in rank_skills(query, ROOT, limit=3)]
            if not set(ranked) & expected:
                misses.append((query, ranked))
            if "cypress" not in query and ranked and ranked[0] == "bosskuai-cypress":
                misses.append((query, "cypress skill took a non-Cypress request"))
        self.assertEqual(misses, [])

    def test_generic_e2e_requests_do_not_reach_the_cypress_skill(self):
        for query in ("write e2e tests for the login session", "write playwright e2e tests for the checkout flow"):
            ranked = [sid for sid, _ in rank_skills(query, ROOT, limit=3)]
            self.assertNotIn("bosskuai-cypress", ranked, query)

    def test_moving_away_from_cypress_goes_to_playwright(self):
        ranked = [sid for sid, _ in rank_skills("migrate our cypress tests to playwright", ROOT, limit=3)]
        self.assertEqual(ranked[0], "e2e-testing")
        self.assertNotIn("bosskuai-cypress", ranked)


if __name__ == "__main__":
    unittest.main()
