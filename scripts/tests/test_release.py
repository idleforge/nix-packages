import subprocess
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from scripts import release


A = "a" * 40
B = "b" * 40
C = "c" * 40
FIRST = release.Release("v0.1.0", A)
SECOND = release.Release("v0.1.1", B)
QUALITY = release.Release("quality-v1.0.0", A)


def tag(name, sha):
    return {"name": name, "commit": {"sha": sha}}


def record(name, **fields):
    return {"tag_name": name, "immutable": True, "draft": False, "prerelease": False} | fields


class Remote(release.GitHub):
    def __init__(self, history=(), main=B):
        self.history = history
        self.tip = main
        self.writes = []
        self.failure = ""

    def pages(self, path):
        if path == "tags":
            return [tag(item.tag, item.revision) for item in self.history]
        if path == "releases":
            return [record(item.tag) for item in self.history]
        raise AssertionError(path)

    def main(self):
        return self.tip

    def create(self, plan):
        self.writes.append(plan)
        if self.failure != "before":
            self.history = (release.Release(plan.tag, plan.revision), *self.history)
        if self.failure:
            raise subprocess.CalledProcessError(1, "gh api")


class ReleaseHistoryTests(unittest.TestCase):
    def test_sequence_starts_at_first_immutable_release(self):
        self.assertEqual(Remote().releases(), ())
        self.assertEqual(release.next_tag(None, release.PACKAGES), "v0.1.0")
        self.assertEqual(Remote((SECOND, FIRST)).releases(), (SECOND, FIRST))
        with self.assertRaises(release.ReleaseError):
            release.Release("v0.2.0", C)

    def test_new_series_fails_closed(self):
        cases = [
            ([tag("quality-v1.0.1", A)], [record("quality-v1.0.1")]),
            ([tag("quality-v1.0.0", A)], [record("quality-v1.0.0", immutable=False)]),
            ([tag("v0.1.0", A)], []),
            ([], [record("v0.1.0")]),
            ([tag("v0.1.0", A)], [record("v0.1.0", immutable=False)]),
            ([tag("v0.1.0", A)], [record("v0.1.0", draft=True)]),
            ([tag("v0.1.0", A)], [record("v0.1.0", prerelease=True)]),
            ([tag("v0.1.0", A), tag("v0.1.0", B)], [record("v0.1.0")]),
            ([tag("v0.1.1", B)], [record("v0.1.1")]),
            ([tag("v0.3.0", A)], [record("v0.3.0")]),
        ]
        for tags, records in cases:
            with self.subTest(tags=tags, records=records), self.assertRaises(release.ReleaseError):
                release.releases(tags, records)


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(".")
        for name, value in (
            ("clean_head", B),
            ("graph", {"linux": {"repository-quality": "lint", "devspace": "new"}}),
            ("baseline_graph", {"linux": {"repository-quality": "lint", "devspace": "old"}}),
        ):
            mock = patch.object(release, name, return_value=value)
            self.addCleanup(mock.stop)
            setattr(self, name, mock.start())
        mock = patch.object(release.subprocess, "run")
        self.addCleanup(mock.stop)
        self.subprocess_run = mock.start()

    def test_first_release_requires_approved_exact_main(self):
        remote = Remote()
        self.assertEqual(release.plan_releases(self.root, remote, ""), [])
        with self.assertRaises(release.ReleaseError):
            release.plan_releases(self.root, remote, A)
        self.subprocess_run.assert_not_called()
        self.assertEqual(release.plan_releases(self.root, remote, B), [
            release.Plan(B, "v0.1.0", None), release.Plan(B, "quality-v1.0.0", None),
        ])
        self.subprocess_run.assert_not_called()
        self.assertEqual(remote.writes, [])

    def test_unpushed_candidate_is_rejected(self):
        with self.assertRaises(release.ReleaseError):
            release.plan_releases(self.root, Remote(main=C), B)
        self.subprocess_run.assert_not_called()

    def test_changed_product_plans_without_building(self):
        plan, = release.plan_releases(self.root, Remote((QUALITY, FIRST)), "")
        self.assertEqual(plan, release.Plan(B, "v0.1.1", FIRST))
        self.assertEqual(release.Plan.decode(asdict(plan)), plan)
        self.subprocess_run.assert_not_called()

    def test_quality_bootstrap_does_not_repeat_product_release(self):
        remote = Remote((SECOND, FIRST))
        self.assertEqual(release.plan_releases(self.root, remote, B), [
            release.Plan(B, "quality-v1.0.0", None),
        ])

    def test_quality_change_advances_both_and_recovers_partial_publication(self):
        self.graph.return_value["linux"]["repository-quality"] = "new lint"
        plans = release.plan_releases(self.root, Remote((QUALITY, FIRST)), "")
        self.assertEqual([plan.tag for plan in plans], ["v0.1.1", "quality-v1.0.1"])
        remote = Remote((SECOND, QUALITY, FIRST))
        self.assertEqual(release.plan_releases(self.root, remote, ""), plans[1:])
        release.publish(self.root, remote, plans[1])
        self.assertEqual(release.plan_releases(self.root, remote, ""), [])

    def test_unchanged_and_already_released_skip_release(self):
        self.baseline_graph.return_value = self.graph.return_value
        self.assertEqual(release.plan_releases(self.root, Remote((FIRST, QUALITY)), ""), [])
        self.assertEqual(release.plan_releases(self.root, Remote((SECOND, FIRST)), ""), [])
        self.subprocess_run.assert_not_called()


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(".")
        self.plan = release.Plan(B, "v0.1.1", FIRST)
        for target, value in ((release, "clean_head"), (release.time, "sleep")):
            mock = patch.object(target, value, return_value=B if value == "clean_head" else None)
            self.addCleanup(mock.stop)
            mock.start()

    def test_repeat_and_lost_response_are_idempotent(self):
        for failure in ("", "after"):
            remote = Remote((FIRST,))
            remote.failure = failure
            release.publish(self.root, remote, self.plan)
            release.publish(self.root, remote, self.plan)
            self.assertEqual(remote.history, (SECOND, FIRST))
            self.assertEqual(remote.writes, [self.plan])

    def test_failed_create_does_not_succeed(self):
        remote = Remote((FIRST,))
        remote.failure = "before"
        with self.assertRaises(subprocess.CalledProcessError):
            release.publish(self.root, remote, self.plan)
        self.assertEqual(remote.history, (FIRST,))
        self.assertEqual(remote.writes, [self.plan])

    def test_delayed_readback_reconciles(self):
        remote = Remote((FIRST,))
        pages = remote.pages
        for hidden in ("tags", "releases"):
            remote.history = (FIRST,)
            remote.writes.clear()
            hidden_once = False

            def delayed(path):
                nonlocal hidden_once
                if remote.writes and path == hidden and not hidden_once:
                    hidden_once = True
                    return [tag(FIRST.tag, A)] if path == "tags" else [record(FIRST.tag)]
                return pages(path)

            with patch.object(remote, "pages", side_effect=delayed):
                release.publish(self.root, remote, self.plan)
            self.assertTrue(hidden_once)
            self.assertEqual(remote.writes, [self.plan])

    def test_superseded_revision_or_changed_baseline_blocks_write(self):
        for remote in (Remote((FIRST,), main=C), Remote((release.Release("v0.1.1", C), FIRST))):
            with self.assertRaises(release.ReleaseError):
                release.publish(self.root, remote, self.plan)
            self.assertEqual(remote.writes, [])

    def test_new_mutable_release_fails_readback(self):
        remote = Remote((FIRST,))
        pages = remote.pages

        def mutable(path):
            if remote.writes and path == "releases":
                return [record(FIRST.tag), record(SECOND.tag, immutable=False)]
            return pages(path)

        with patch.object(remote, "pages", side_effect=mutable), self.assertRaises(release.ReleaseError):
            release.publish(self.root, remote, self.plan)
        self.assertEqual(remote.writes, [self.plan])


if __name__ == "__main__":
    unittest.main()
