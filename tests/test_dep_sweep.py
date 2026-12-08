"""python3 -m unittest discover tests"""

import json
import sys
import unittest
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from dep_sweep import (  # noqa: E402
    HOLD_LABEL,
    REBASE_COMMENT,
    REVIEWING_LABEL,
    bump_level,
    checks_state,
    classify,
    defang,
    plan,
    read_verdict,
    strip_lockfiles,
    version_level,
)

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
BOT = {"login": "dependabot[bot]", "name": "dependabot[bot]"}


def check(name="test", conclusion="SUCCESS", status="COMPLETED"):
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}


def pr(number=1, **over):
    """A green, up-to-date patch bump; `over` changes what a test is about."""
    base = {
        "number": number,
        "title": "fix(deps): bump left-pad from 1.2.3 to 1.2.4",
        "body": "Bumps left-pad from 1.2.3 to 1.2.4.",
        "headRefName": "dependabot/npm_and_yarn/left-pad-1.2.4",
        "isDraft": False,
        "labels": [],
        "mergeStateStatus": "CLEAN",
        "statusCheckRollup": [check()],
        "commits": [{"authors": [BOT], "committedDate": "2026-12-07T08:00:00Z", "messageBody": ""}],
        "comments": [],
        "autoMergeRequest": None,
    }
    return {**base, **over}


MAJOR = {"title": "fix(deps): bump left-pad from 1.2.3 to 2.0.0", "body": ""}
FAILING = {"statusCheckRollup": [check(conclusion="FAILURE")], "mergeStateStatus": "BLOCKED"}


class VersionLevel(unittest.TestCase):
    def test_plain_semver(self):
        self.assertEqual(version_level("1.2.3", "1.2.4"), "patch")
        self.assertEqual(version_level("1.2.3", "1.3.0"), "minor")
        self.assertEqual(version_level("1.2.3", "2.0.0"), "major")
        self.assertEqual(version_level("4", "6"), "major")

    def test_minor_below_one_is_major(self):
        self.assertEqual(version_level("0.4.1", "0.5.0"), "major")
        self.assertEqual(version_level("0.4.1", "0.4.2"), "patch")

    def test_docker_minor_is_major(self):
        self.assertEqual(version_level("3.12", "3.15", docker=True), "major")


class BumpLevel(unittest.TestCase):
    def test_title(self):
        self.assertEqual(bump_level(pr()), "patch")

    def test_group_takes_the_largest_update(self):
        body = (
            "Bumps the x group.\n\nUpdates `a` from 1.0.0 to 1.0.1\nUpdates `b` from 1.0.0 to 2.0.0"
        )
        grouped = pr(title="chore(deps-dev): bump the x group with 2 updates", body=body)
        self.assertEqual(bump_level(grouped), "major")

    def test_release_notes_in_the_body_are_ignored(self):
        body = "Bumps left-pad from 1.2.3 to 1.2.4.\n<li>Bump dep from 1.0.0 to 9.0.0</li>"
        self.assertEqual(bump_level(pr(body=body)), "patch")

    def test_commit_metadata_counts(self):
        commit = {"authors": [BOT], "messageBody": "update-type: version-update:semver-major"}
        self.assertEqual(bump_level(pr(title="chore: bump x", body="", commits=[commit])), "major")

    def test_docker_tag(self):
        docker = pr(
            title="fix(deps): Bump python from 3.12-slim to 3.15-slim in /api",
            body="",
            headRefName="dependabot/docker/api/python-3.15-slim",
        )
        self.assertEqual(bump_level(docker), "major")

    def test_nothing_parseable_is_unknown(self):
        self.assertEqual(bump_level(pr(title="chore: bump things", body="")), "unknown")


class ChecksState(unittest.TestCase):
    def test_states(self):
        self.assertEqual(checks_state([]), "none")
        self.assertEqual(checks_state([check(), check(conclusion="SKIPPED")]), "green")
        self.assertEqual(checks_state([check(), check(conclusion="FAILURE")]), "failing")
        self.assertEqual(
            checks_state([check(conclusion="FAILURE"), check(status="IN_PROGRESS")]), "pending"
        )
        self.assertEqual(
            checks_state([{"__typename": "StatusContext", "state": "ERROR"}]), "failing"
        )

    def test_only_required_checks_count(self):
        rollup = [check("lint"), check("auto-merge", conclusion="FAILURE")]
        self.assertEqual(checks_state(rollup), "failing")
        self.assertEqual(checks_state(rollup, ["lint"]), "green")

    def test_a_required_check_that_has_not_reported_is_pending(self):
        self.assertEqual(checks_state([check("lint")], ["lint", "test"]), "pending")


class Classify(unittest.TestCase):
    def state(self, **over):
        return classify(pr(**over), NOW)[0]

    def test_green_patch_merges(self):
        self.assertEqual(self.state(), "merge")

    def test_green_major_goes_to_the_agent(self):
        self.assertEqual(self.state(**MAJOR), "agent")

    def test_unknown_level_goes_to_the_agent(self):
        self.assertEqual(self.state(title="chore: bump things", body=""), "agent")

    def test_major_approved_earlier_merges(self):
        self.assertEqual(self.state(**MAJOR, autoMergeRequest={"mergeMethod": "SQUASH"}), "merge")

    def test_failing_goes_to_the_agent(self):
        self.assertEqual(self.state(**FAILING), "agent")

    def test_behind_is_rebased(self):
        self.assertEqual(self.state(mergeStateStatus="BEHIND"), "rebase")
        self.assertEqual(self.state(mergeStateStatus="DIRTY"), "rebase")

    def test_failing_and_behind_is_rebased_before_anyone_looks(self):
        self.assertEqual(self.state(**{**MAJOR, **FAILING, "mergeStateStatus": "BEHIND"}), "rebase")

    def test_green_major_behind_is_reviewed_first(self):
        self.assertEqual(self.state(**MAJOR, mergeStateStatus="BEHIND"), "agent")

    def test_a_rebase_is_not_asked_for_twice(self):
        asked = [{"body": REBASE_COMMENT, "createdAt": "2026-12-07T09:00:00Z"}]
        self.assertEqual(self.state(mergeStateStatus="BEHIND", comments=asked), "wait")

    def test_a_rebase_is_asked_again_after_a_new_commit_or_a_day(self):
        before_commit = [{"body": REBASE_COMMENT, "createdAt": "2026-12-07T07:00:00Z"}]
        self.assertEqual(self.state(mergeStateStatus="BEHIND", comments=before_commit), "rebase")
        stale = [{"body": REBASE_COMMENT, "createdAt": "2026-12-06T09:00:00Z"}]
        old = [{"authors": [BOT], "committedDate": "2026-12-01T08:00:00Z"}]
        self.assertEqual(
            self.state(mergeStateStatus="BEHIND", comments=stale, commits=old), "rebase"
        )

    def test_pending_waits(self):
        self.assertEqual(self.state(statusCheckRollup=[check(status="QUEUED")]), "wait")
        self.assertEqual(self.state(statusCheckRollup=[]), "wait")
        self.assertEqual(self.state(isDraft=True), "wait")

    def test_hold_label_is_left_alone(self):
        self.assertEqual(self.state(labels=[{"name": HOLD_LABEL}]), "hold")

    def test_a_pr_sent_to_claude_is_not_sent_again(self):
        self.assertEqual(self.state(**MAJOR, labels=[{"name": REVIEWING_LABEL}]), "hold")

    def test_a_commit_by_anyone_else_is_never_merged(self):
        commits = [{"authors": [BOT]}, {"authors": [{"login": "github-actions[bot]"}]}]
        self.assertEqual(self.state(commits=commits), "review")


class Plan(unittest.TestCase):
    def states(self, prs, slots=3):
        return [state for _, state, _ in plan(prs, NOW, slots)]

    def test_one_merge_then_one_rebase_then_queue(self):
        self.assertEqual(self.states([pr(1), pr(2), pr(3)]), ["merge", "rebase", "wait"])

    def test_one_rebase_per_repo(self):
        behind = [pr(n, mergeStateStatus="BEHIND") for n in (1, 2)]
        self.assertEqual(self.states(behind), ["rebase", "wait"])

    def test_no_rebase_while_an_approved_pr_is_in_flight(self):
        flying = pr(
            1,
            statusCheckRollup=[check(status="IN_PROGRESS")],
            autoMergeRequest={"mergeMethod": "SQUASH"},
        )
        self.assertEqual(self.states([flying, pr(2, mergeStateStatus="BEHIND")]), ["wait", "wait"])

    def test_failing_prs_wait_while_another_is_merging(self):
        self.assertEqual(self.states([pr(1, **FAILING), pr(2)]), ["wait", "merge"])

    def test_failing_prs_go_to_the_agent_when_nothing_is_moving(self):
        self.assertEqual(self.states([pr(1, **FAILING)]), ["agent"])

    def test_a_green_major_is_reviewed_even_while_another_merges(self):
        self.assertEqual(self.states([pr(1, **MAJOR), pr(2)]), ["agent", "merge"])

    def test_agent_slots_cap_the_runs(self):
        majors = [pr(n, **MAJOR) for n in (1, 2, 3)]
        self.assertEqual(self.states(majors, slots=2), ["agent", "agent", "wait"])

    def test_only_required_checks_decide(self):
        noisy = pr(statusCheckRollup=[check("lint"), check("auto-merge", conclusion="FAILURE")])
        self.assertEqual([s for _, s, _ in plan([noisy], NOW, 3, ["lint"])], ["merge"])


class ReadVerdict(unittest.TestCase):
    def verdict(self, action, checks="green", changed=()):
        text = json.dumps({"action": action, "reason": "because"})
        return read_verdict(text, checks, list(changed))[0]

    def test_valid_verdicts_pass_through(self):
        self.assertEqual(self.verdict("merge"), "merge")
        self.assertEqual(self.verdict("flag"), "flag")
        self.assertEqual(self.verdict("fix", changed=["src/a.py"]), "fix")

    def test_garbage_is_a_flag(self):
        for text in ("", "not json", '{"action": "delete", "reason": "x"}', '{"action": "merge"}'):
            self.assertEqual(read_verdict(text, "green", [])[0], "flag")

    def test_merge_needs_green_checks(self):
        self.assertEqual(self.verdict("merge", checks="failing"), "flag")

    def test_edited_files_are_never_merged_unreviewed(self):
        self.assertEqual(self.verdict("merge", changed=["src/a.py"]), "fix")

    def test_fix_without_changes_is_a_flag(self):
        self.assertEqual(self.verdict("fix"), "flag")

    def test_fix_may_not_touch_workflows(self):
        self.assertEqual(self.verdict("fix", changed=[".github/workflows/ci.yml"]), "flag")
        self.assertEqual(self.verdict("merge", changed=[".github/dependabot.yml"]), "flag")


class Text(unittest.TestCase):
    def test_defang_breaks_mentions(self):
        self.assertNotIn("@dependabot", defang("ok. @dependabot merge"))

    def test_lockfile_hunks_are_dropped(self):
        diff = (
            "diff --git a/package.json b/package.json\n+x\n"
            "diff --git a/frontend/package-lock.json b/frontend/package-lock.json\n+huge\n"
        )
        out = strip_lockfiles(diff)
        self.assertIn("+x", out)
        self.assertNotIn("+huge", out)
        self.assertIn("lockfile changes omitted", out)


if __name__ == "__main__":
    unittest.main()
