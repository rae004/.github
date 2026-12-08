"""python3 -m unittest discover tests"""

import json
import sys
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dep_sweep  # noqa: E402
from dep_sweep import (  # noqa: E402
    CHECKS_RUNNING,
    HOLD_LABEL,
    IGNORED,
    POLL,
    PR_WAIT,
    REBASE_COMMENT,
    REVIEWING_LABEL,
    RUN_LIMIT,
    UNSETTLED,
    bump_level,
    busy,
    checks_state,
    classify,
    defang,
    drain,
    in_flight,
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
        "url": f"https://example.test/pull/{number}",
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

    def test_a_rebase_dependabot_has_not_answered_gets_its_own_reason(self):
        # NOW is 12:00 and the PR's last commit is 08:00.
        old = [{"body": REBASE_COMMENT, "createdAt": "2026-12-07T11:40:00Z"}]
        fresh = [{"body": REBASE_COMMENT, "createdAt": "2026-12-07T11:55:00Z"}]
        self.assertEqual(
            classify(pr(mergeStateStatus="BEHIND", comments=old), NOW), ("wait", IGNORED)
        )
        self.assertEqual(
            classify(pr(mergeStateStatus="BEHIND", comments=fresh), NOW),
            ("wait", "rebase requested"),
        )

    def test_running_checks_and_an_unknown_merge_state_have_their_own_reasons(self):
        running = pr(statusCheckRollup=[check(status="QUEUED")])
        self.assertEqual(classify(running, NOW), ("wait", CHECKS_RUNNING))
        self.assertEqual(classify(pr(mergeStateStatus="UNKNOWN"), NOW), ("wait", UNSETTLED))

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

    def test_an_unanswered_rebase_does_not_hold_up_the_next_pr(self):
        old = [{"body": REBASE_COMMENT, "createdAt": "2026-12-07T11:40:00Z"}]
        ignored = pr(
            1,
            mergeStateStatus="BEHIND",
            comments=old,
            autoMergeRequest={"mergeMethod": "SQUASH"},
        )
        self.assertEqual(
            self.states([ignored, pr(2, mergeStateStatus="BEHIND")]), ["wait", "rebase"]
        )

    def test_a_fresh_rebase_request_still_holds_the_queue(self):
        fresh = [{"body": REBASE_COMMENT, "createdAt": "2026-12-07T11:55:00Z"}]
        asked = pr(
            1,
            mergeStateStatus="BEHIND",
            comments=fresh,
            autoMergeRequest={"mergeMethod": "SQUASH"},
        )
        self.assertEqual(self.states([asked, pr(2, mergeStateStatus="BEHIND")]), ["wait", "wait"])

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


class InFlight(unittest.TestCase):
    def test_the_rebased_pr_is_waited_on_before_the_merged_one(self):
        rows = [(pr(1), "merge", ""), (pr(2), "rebase", ""), (pr(3), "wait", "")]
        self.assertEqual(in_flight(rows), 2)

    def test_a_lone_merge_is_waited_on(self):
        self.assertEqual(in_flight([(pr(1), "merge", "")]), 1)

    def test_a_pr_from_an_earlier_run_with_auto_merge_on(self):
        flying = pr(4, autoMergeRequest={"mergeMethod": "SQUASH"})
        self.assertEqual(in_flight([(pr(3), "wait", ""), (flying, "wait", "")]), 4)

    def test_nothing_to_wait_on(self):
        rows = [(pr(1), "wait", ""), (pr(2), "hold", ""), (pr(3), "agent", "")]
        self.assertIsNone(in_flight(rows))

    def test_a_pr_only_running_its_checks_is_waited_on(self):
        rows = [
            (pr(1), "hold", ""),
            (pr(2), "wait", CHECKS_RUNNING),
            (pr(3), "wait", CHECKS_RUNNING),
        ]
        self.assertEqual(in_flight(rows), 2)

    def test_a_pr_github_has_not_settled_is_waited_on(self):
        self.assertEqual(in_flight([(pr(5), "wait", UNSETTLED)]), 5)

    def test_other_waits_do_not_hold_a_repo(self):
        rows = [(pr(1), "wait", "draft"), (pr(2), "wait", "no checks reported")]
        self.assertIsNone(in_flight(rows))

    def test_a_pr_dependabot_is_not_answering_is_not_waited_on(self):
        ignored = pr(1, autoMergeRequest={"mergeMethod": "SQUASH"})
        self.assertIsNone(in_flight([(ignored, "wait", IGNORED)]))
        self.assertEqual(in_flight([(ignored, "wait", IGNORED), (pr(2), "rebase", "")]), 2)

    def test_a_rebase_still_comes_before_running_checks(self):
        rows = [(pr(1), "wait", CHECKS_RUNNING), (pr(2), "rebase", "")]
        self.assertEqual(in_flight(rows), 2)


class Busy(unittest.TestCase):
    def view(self, **over):
        base = {
            "state": "OPEN",
            "autoMergeRequest": None,
            "mergeStateStatus": "CLEAN",
            "statusCheckRollup": [check()],
        }
        return {**base, **over}

    def test_a_merged_or_closed_pr_is_done(self):
        self.assertFalse(busy(self.view(state="MERGED")))
        self.assertFalse(busy(self.view(state="CLOSED")))

    def test_running_checks_are_waited_for(self):
        self.assertTrue(busy(self.view(statusCheckRollup=[check(status="IN_PROGRESS")])))

    def test_an_unknown_merge_state_is_waited_for(self):
        self.assertTrue(busy(self.view(mergeStateStatus="UNKNOWN")))

    def test_auto_merge_is_waited_for_whether_green_or_behind(self):
        on = {"mergeMethod": "SQUASH"}
        self.assertTrue(busy(self.view(autoMergeRequest=on)))
        self.assertTrue(busy(self.view(autoMergeRequest=on, mergeStateStatus="BEHIND")))

    def test_green_without_auto_merge_is_ready_for_its_next_pass(self):
        self.assertFalse(busy(self.view()))

    def test_failed_checks_end_the_wait_even_with_auto_merge_on(self):
        failed = self.view(
            autoMergeRequest={"mergeMethod": "SQUASH"},
            statusCheckRollup=[check(conclusion="FAILURE")],
        )
        self.assertFalse(busy(failed))

    def test_only_required_checks_count(self):
        noisy = self.view(statusCheckRollup=[check("lint"), check("extra", status="QUEUED")])
        self.assertTrue(busy(noisy))
        self.assertFalse(busy(noisy, ["lint"]))


class RequiredChecks(unittest.TestCase):
    def test_a_repo_is_read_once_per_run(self):
        settings = {"required_status_checks": ["lint"]}
        dep_sweep.required_checks.cache_clear()
        self.addCleanup(dep_sweep.required_checks.cache_clear)
        with mock.patch.object(dep_sweep, "fetch_settings", return_value=settings) as fetch:
            self.assertEqual(dep_sweep.required_checks("o/r"), ["lint"])
            self.assertEqual(dep_sweep.required_checks("o/r"), ["lint"])
        fetch.assert_called_once()


class Drain(unittest.TestCase):
    """`drain` with a fake clock: each sleep moves time forward, nothing waits."""

    def setUp(self):
        self.now = 0.0
        self.sweeps: list[str] = []
        self.said: list[str] = []
        patcher = mock.patch.object(dep_sweep, "summarize", self.said.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def sleep(self, seconds):
        self.now += seconds

    def run_drain(self, repos, queues, merges_after=POLL):
        """`queues` maps a repo to the PRs each pass will wait on, in order.
        A PR counts as merged `merges_after` seconds after its pass."""
        started: dict[tuple[str, int], float] = {}

        def sweep(repo):
            self.sweeps.append(repo)
            number = queues[repo].pop(0) if queues[repo] else None
            if number is not None:
                started[(repo, number)] = self.now
            return number, 0

        def is_open(repo, number):
            return self.now - started[(repo, number)] < merges_after

        return drain(repos, sweep, is_open, lambda: self.now, self.sleep)

    def test_stops_at_once_when_nothing_is_in_flight(self):
        self.run_drain(["a", "b"], {"a": [], "b": []})
        self.assertEqual(self.sweeps, ["a", "b"])
        self.assertEqual(self.now, 0)

    def test_moves_to_the_next_pr_once_the_one_in_flight_has_merged(self):
        self.run_drain(["a"], {"a": [1, 2, 3]})
        # Three passes that each put a PR in flight, and a fourth that finds none.
        self.assertEqual(self.sweeps, ["a", "a", "a", "a"])
        self.assertEqual(self.now, 3 * POLL)

    def test_only_repos_with_a_pr_in_flight_are_swept_again(self):
        self.run_drain(["a", "b"], {"a": [1], "b": []})
        self.assertEqual(self.sweeps, ["a", "b", "a"])

    def test_a_stalled_pr_gets_one_more_pass_and_then_its_repo_is_dropped(self):
        self.run_drain(["a"], {"a": [1]}, merges_after=float("inf"))
        self.assertEqual(self.sweeps, ["a", "a"])  # the second pass finds nothing new
        self.assertLessEqual(self.now, PR_WAIT + 2 * POLL)
        self.assertEqual(sum("stalled" in line for line in self.said), 1)

    def test_the_run_carries_on_when_that_pass_names_a_different_pr(self):
        self.run_drain(["a"], {"a": [1, 2]}, merges_after=float("inf"))
        # #1 stalls, the extra pass names #2, #2 stalls, the last pass names nothing.
        self.assertEqual(self.sweeps, ["a", "a", "a"])
        self.assertLessEqual(self.now, 2 * PR_WAIT + 4 * POLL)
        self.assertEqual(sum("stalled" in line for line in self.said), 2)

    def test_a_stall_in_one_repo_does_not_stop_another(self):
        self.run_drain(["a", "b"], {"a": [1], "b": [7, 8]}, merges_after=float("inf"))
        self.assertEqual(self.sweeps.count("a"), 2)
        self.assertEqual(self.sweeps.count("b"), 3)

    def test_a_pass_that_waits_on_the_same_pr_again_does_not_restart_its_clock(self):
        # Never busy, and every pass names PR 1 again: only the 15 minutes end it.
        drain(["a"], lambda repo: (1, 0), lambda repo, number: False, lambda: self.now, self.sleep)
        self.assertLessEqual(self.now, PR_WAIT + 2 * POLL)
        self.assertEqual(sum("stalled" in line for line in self.said), 1)

    def test_starts_nothing_new_after_the_run_limit(self):
        endless = {"a": list(range(1, 10_000))}
        self.run_drain(["a"], endless, merges_after=10 * 60)
        self.assertLessEqual(self.now, RUN_LIMIT + POLL)
        self.assertLessEqual(len(self.sweeps), RUN_LIMIT // (10 * 60) + 1)
        self.assertTrue(any("45-minute limit" in line for line in self.said))

    def test_a_dry_run_is_one_pass_and_changes_nothing(self):
        sleep = mock.Mock()
        with (
            mock.patch.dict("os.environ", {"DRY_RUN": "true"}, clear=False),
            mock.patch.object(dep_sweep, "fleet_slugs", return_value=["o/r"]),
            mock.patch.object(dep_sweep, "open_prs", return_value=[pr(1), pr(2)]) as listed,
            mock.patch.object(dep_sweep, "required_checks", return_value=[]),
            mock.patch.object(dep_sweep, "enable_auto_merge") as merge,
            mock.patch.object(dep_sweep, "comment") as comment,
            mock.patch.object(dep_sweep, "emit"),
        ):
            self.assertEqual(dep_sweep.triage(sleep=sleep), 0)
        listed.assert_called_once()
        sleep.assert_not_called()
        merge.assert_not_called()
        comment.assert_not_called()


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
