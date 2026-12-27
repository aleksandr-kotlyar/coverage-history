from datetime import datetime, timezone
import os
import unittest
from unittest.mock import call, patch

from ci import cleanup_images as cleanup


RELEASE = "a" * 40
PREVIOUS = "b" * 40
MASTER = "c" * 40
OLD = "d" * 40
NEW = "e" * 40
PROTECTED = {RELEASE, PREVIOUS, MASTER}
CUTOFF = datetime(2026, 12, 1, tzinfo=timezone.utc)
BEFORE = "2026-11-30T23:59:59Z"
AFTER = "2026-12-01T04:00:00+03:00"


def version(number, *tags, created=BEFORE):
    return {"id": number, "created_at": created, "metadata": {"container": {"tags": list(tags)}}}


class CleanupTest(unittest.TestCase):
    @patch("subprocess.check_output")
    def test_release_scope_protects_lightweight_and_annotated_tags_and_master(self, git):
        refs = (
            f"{MASTER}\trefs/heads/master\n"
            f"{PREVIOUS}\trefs/tags/v1.0.0\n"
            f"{'f' * 40}\trefs/tags/v2.0.0\n"
            f"{RELEASE}\trefs/tags/v2.0.0^{{}}\n"
        )
        head = f"{RELEASE} {int(CUTOFF.timestamp())}"
        git.side_effect = [refs, head, refs, head, refs, head]
        self.assertEqual(cleanup.release_scope("v2.0.0"), (RELEASE, PROTECTED, CUTOFF))
        for tag in ("v1.0.0", "master"):
            with self.assertRaises(ValueError):
                cleanup.release_scope(tag)

    @patch.dict(os.environ, GITHUB_REPOSITORY="owner/app")
    @patch("ci.cleanup_images.time.sleep")
    @patch("ci.cleanup_images.request")
    def test_ghcr_waits_for_matching_release_and_keeps_platforms_and_aliases(self, request, sleep):
        request.side_effect = [
            [version(1, "v2.0.0", OLD), version(2, RELEASE)],
            [version(1, "v2.0.0", RELEASE), version(2, PREVIOUS), version(3, MASTER),
             version(4), version(5, OLD, "custom"), version(6, NEW, created=AFTER),
             version(7, OLD, created=CUTOFF.isoformat()), version(8, OLD)],
        ]
        images = list(cleanup.ghcr_images({}, "v2.0.0", RELEASE, PROTECTED, CUTOFF))
        sleep.assert_called_once()
        self.assertEqual(images, [("https://api.github.com/users/owner/packages/container/app/versions/8", [OLD])])

    @patch.dict(os.environ, CI_API_V4_URL="https://gitlab.test", CI_PROJECT_ID="1",
                CI_REGISTRY_IMAGE="registry.test/owner/app")
    @patch("ci.cleanup_images.request")
    def test_gitlab_only_checks_intermediate_sha_tags_in_the_root_repository(self, request):
        request.side_effect = [
            [{"location": "registry.test/owner/app/other", "id": 2},
             {"location": "registry.test/owner/app", "id": 3}],
            [{"name": t} for t in [RELEASE, MASTER, PREVIOUS, "latest", OLD, NEW]],
            {"created_at": BEFORE}, {"created_at": AFTER},
        ]
        images = list(cleanup.gitlab_images({}, RELEASE, PROTECTED, CUTOFF))
        url = "https://gitlab.test/projects/1/registry/repositories/3/tags"
        self.assertEqual(images, [(f"{url}/{OLD}", [OLD])])
        self.assertEqual(request.call_args_list[-2:], [call(f"{url}/{OLD}", {}), call(f"{url}/{NEW}", {})])

    @patch.dict(os.environ, GITHUB_REPOSITORY="owner/app", GITHUB_TOKEN="test")
    @patch("builtins.print")
    @patch("ci.cleanup_images.release_scope")
    @patch("ci.cleanup_images.request")
    def test_preview_and_apply_finish_pagination_and_recheck_new_release_tags(self, request, scope, log):
        scope.side_effect = [(RELEASE, PROTECTED, CUTOFF)] * 2 + [(RELEASE, PROTECTED | {NEW}, CUTOFF)]
        first = [version(1, RELEASE, "v2.0.0"), version(2, OLD)] + [version(3)] * 98
        second = [version(4, NEW)]
        request.side_effect = [first, second, first, second, None]
        args = ["cleanup_images.py", "ghcr", "v2.0.0"]
        with patch("sys.argv", args):
            cleanup.main()
        log.assert_any_call("Would delete", OLD, flush=True)
        log.assert_any_call("Would delete", NEW, flush=True)
        self.assertEqual(request.call_count, 2)
        self.assertTrue(request.call_args.args[0].endswith("page=2"))
        with patch("sys.argv", args + ["--apply"]):
            cleanup.main()
        self.assertEqual(request.call_count, 5)
        request.assert_called_with("https://api.github.com/users/owner/packages/container/app/versions/2",
                                   {"Authorization": "Bearer test"}, "DELETE")

    @patch.dict(os.environ, GITHUB_REPOSITORY="owner/app")
    @patch("ci.cleanup_images.time.monotonic", side_effect=[0, 601])
    @patch("ci.cleanup_images.request", return_value=[version(1, OLD)])
    def test_ghcr_stops_without_release_image(self, request, clock):
        with self.assertRaises(RuntimeError):
            list(cleanup.ghcr_images({}, "v2.0.0", RELEASE, PROTECTED, CUTOFF))
        request.assert_called_once()

    @patch.dict(os.environ, CI_API_V4_URL="https://gitlab.test", CI_PROJECT_ID="1",
                CI_REGISTRY_IMAGE="registry.test/owner/app")
    @patch("ci.cleanup_images.request")
    def test_gitlab_stops_without_release_image(self, request):
        request.side_effect = [[{"location": "registry.test/owner/app", "id": 3}], [{"name": OLD}]]
        with self.assertRaises(RuntimeError):
            list(cleanup.gitlab_images({}, RELEASE, PROTECTED, CUTOFF))
        self.assertEqual(request.call_count, 2)
