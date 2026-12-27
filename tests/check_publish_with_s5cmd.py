"""Checks scripts/publish_s3.sh with the real s5cmd binary and a fake S3 on 127.0.0.1.

Run: python3 tests/check_publish_with_s5cmd.py

Nothing leaves the machine: the storage is an in-process HTTP server on the loopback
interface, no bucket and no real credentials are used. The file name does not start with
"test", so `python3 -m unittest discover -s tests` does not pick it up.
"""

import hashlib
import hmac
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
INDEXER_DIR = Path(os.environ.get("COVERAGE_INDEXER_DIR", REPO_ROOT))
SCRIPT = INDEXER_DIR / "scripts" / "publish_s3.sh"
# The s3cfg of the check: a secret with "=", the endpoint of the fake storage, the region.
S3CFG = "access_key = {access}\nsecret_key = {secret}\nhost_base = {host}\nuse_https = False\nbucket_location = {region}\n"
ACCESS_KEY = "TESTKEY123"
# The secret key contains "=" on purpose: its value starts after the first "=" of the line.
SECRET_KEY = "abc=def/ghi="


def load_test_module():
    spec = importlib.util.spec_from_file_location("test_indexer", REPO_ROOT / "tests" / "test_indexer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


T = load_test_module()
S3_NS = "http://s3.amazonaws.com/doc/2006-03-01/"
XML_ERROR = '<?xml version="1.0"?><Error><Code>{code}</Code><Message>{message}</Message></Error>'


def xml_response(tag, inner):
    return f'<?xml version="1.0"?><{tag} xmlns="{S3_NS}">{inner}</{tag}>'.encode("utf-8")


class FakeS3:
    """In-memory S3 on 127.0.0.1: lists, downloads and stores objects, records every request."""

    def __init__(self):
        self.objects = {}
        self.requests = []
        self.fail_listing = False
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, status, body, content_type="application/xml"):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def handle_request(self):
                payload = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                url = urlsplit(self.path)
                query = dict(parse_qsl(url.query, keep_blank_values=True))
                fake.requests.append(
                    {
                        "method": self.command,
                        "path": url.path,
                        "query": query,
                        "raw_query": url.query,
                        "headers": self.headers,
                        "payload": payload,
                    }
                )
                if self.headers["Host"].startswith(f"{T.BUCKET}."):
                    bucket, key = T.BUCKET, url.path.lstrip("/")
                else:
                    bucket, _, key = url.path.lstrip("/").partition("/")
                if "list-type" in query:
                    if fake.fail_listing:
                        return self.reply(403, XML_ERROR.format(code="AccessDenied", message="denied").encode("utf-8"))
                    prefix = query.get("prefix", "")
                    with fake.lock:
                        keys = sorted(k for k in fake.objects if k.startswith(prefix))
                    contents = "".join(
                        f"<Contents><Key>{k}</Key><Size>{len(fake.objects[k])}</Size><ETag>&quot;d41d&quot;</ETag></Contents>" for k in keys
                    )
                    body = xml_response(
                        "ListBucketResult",
                        f"<Name>{bucket}</Name><Prefix>{prefix}</Prefix><KeyCount>{len(keys)}</KeyCount>"
                        f"<MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated>{contents}",
                    )
                    return self.reply(200, body)
                if self.command == "PUT":
                    with fake.lock:
                        fake.objects[key] = payload
                    return self.reply(200, b"")
                with fake.lock:
                    body = fake.objects.get(key)
                if body is None:
                    return self.reply(404, XML_ERROR.format(code="NoSuchKey", message="The specified key does not exist.").encode("utf-8"))
                return self.reply(200, body, "application/octet-stream")

            do_GET = do_PUT = do_HEAD = do_POST = handle_request

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def host(self):
        return f"127.0.0.1:{self.server.server_address[1]}"

    def start(self):
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def methods(self):
        return [request["method"] for request in self.requests]

    def uploaded_keys(self):
        return [request["path"].lstrip("/") for request in self.requests if request["method"] == "PUT"]

    def object(self, key):
        return self.objects[key]


def signing_key(secret, date, region):
    key = ("AWS4" + secret).encode("utf-8")
    for part in (date, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode("utf-8"), hashlib.sha256).digest()
    return key


def request_is_signed_with(request, secret, region):
    """Recomputes the SigV4 signature of a request with the given secret key."""
    authorization = request["headers"].get("Authorization", "")
    match = re.fullmatch(
        r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\d{8})/([^/]+)/s3/aws4_request, SignedHeaders=([^,]+), Signature=([0-9a-f]+)",
        authorization,
    )
    if not match:
        return False
    scope_date, scope_region, signed_headers, signature = match.group(2), match.group(3), match.group(4), match.group(5)
    headers = [name.strip() for name in signed_headers.split(";")]
    canonical_headers = "".join(f"{name}:{' '.join(request['headers'][name].split())}\n" for name in headers)
    query = "&".join(sorted(request["raw_query"].split("&"))) if request["raw_query"] else ""
    payload_hash = request["headers"].get("x-amz-content-sha256", hashlib.sha256(request["payload"]).hexdigest())
    canonical_request = "\n".join([request["method"], request["path"], query, canonical_headers, signed_headers, payload_hash])
    amz_date = request["headers"]["x-amz-date"]
    string_to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, f"{scope_date}/{scope_region}/s3/aws4_request", hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()]
    )
    expected = hmac.new(signing_key(secret, scope_date, scope_region), string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature) and scope_region == region


class PublishWithRealS5cmd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("s5cmd"):
            raise unittest.SkipTest("s5cmd is not installed")
        cls.cli_help = subprocess.run(["s5cmd", "--help"], capture_output=True, text=True, check=True).stdout

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="coverage-indexer-s5cmd-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.fake = FakeS3()
        self.fake.start()
        self.addCleanup(self.fake.stop)
        self.s3cfg = self.base / "s3cfg"
        self.s3cfg.write_text(
            S3CFG.format(access=ACCESS_KEY, secret=SECRET_KEY, host=self.fake.host, region=T.REGION),
            encoding="utf-8",
        )

    def publish(self, name, pipeline_id=T.PIPELINE_ID, **overrides):
        workspace = T.make_workspace(self.base, name)
        env = {
            **T.clean_env(),
            **T.ci_env(pipeline_id=pipeline_id),
            "HOME": str(self.base / "home"),
            "COVERAGE_BUCKET": T.BUCKET,
            "COVERAGE_LAYOUT": "s3",
            "COVERAGE_SERVICE": "dsp",
            "COVERAGE_S3_PREFIX": "coverage",
            "COVERAGE_INDEXER_DIR": str(INDEXER_DIR),
            "COVERAGE_S3CFG": str(self.s3cfg),
            "COVERAGE_TARGETS": json.dumps([T.S3_TARGET]),
        }
        env.pop("S3_ADDRESSING_STYLE", None)
        env.update(overrides)
        return subprocess.run(["sh", str(SCRIPT)], cwd=workspace, env=env, capture_output=True, text=True, check=False)

    def test_same_project_name_in_different_groups_has_separate_history(self):
        for pipeline, group in (("100", "team/a"), ("101", "team/b"), ("102", "team/a")):
            result = self.publish(pipeline, pipeline, CI_PROJECT_PATH=f"{group}/{T.PROJECT}")
            self.assertEqual(result.returncode, 0, result.stderr)

        for group, expected in (("team/a", ["102", "100"]), ("team/b", ["101"])):
            root = f"coverage/{group}/{T.PROJECT}/dsp"
            page = self.fake.object(f"{root}/branches/{T.BRANCH_KEY}/index.html")
            history = T.embedded_data(page.decode())
            self.assertEqual([run["pipeline_id"] for run in history["runs"]], expected)

    def test_diff_script_gets_the_selected_objects_without_storage_credentials(self):
        tool = self.base / "compare"
        tool.write_text("""#!/bin/sh
set -eu
test -z "${AWS_SECRET_ACCESS_KEY-}${AWS_ACCESS_KEY_ID-}${COVERAGE_S3CFG-}${COVERAGE_BUCKET-}"
echo "$COVERAGE_PROJECT/$COVERAGE_SERVICE" > "$COVERAGE_DIFF_DIR/index.html"
cat "$COVERAGE_BASE_FILE" "$COVERAGE_CURRENT_FILE" >> "$COVERAGE_DIFF_DIR/index.html"
""")
        tool.chmod(0o755)
        raw = self.base / "data.info"
        for pipeline, branch in (("100", "main"), ("101", T.BRANCH), ("102", T.BRANCH)):
            raw.write_text(f"run {pipeline}\n")
            result = self.publish(pipeline, pipeline, COVERAGE_BRANCH=branch, CI_DEFAULT_BRANCH="main",
                                  COVERAGE_DIFF_SCRIPT=tool,
                                  COVERAGE_TARGETS=json.dumps([dict(T.S3_TARGET, diff_input=str(raw))]))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(T.BUCKET, result.stderr + result.stdout)
        run = f"{T.SERVICE_ROOT}/branches/{T.BRANCH_KEY}/102-{T.SHORT_SHA}"
        for base in ("100", "101"):
            report = self.fake.object(f"{run}/diff/{base}/index.html")
            self.assertEqual(report.decode(), f"{T.PROJECT}/dsp\nrun {base}\nrun 102\n")

    def test_report_file_retained_only_for_comparisons(self):
        raw = self.base / "coverage.xml"
        raw.write_text('<coverage line-rate="0.75"/>')
        for pipeline, script in (("100", ""), ("101", "./compare")):
            result = self.publish(pipeline, pipeline, COVERAGE_TARGETS="", COVERAGE_REPORT_FILE=str(raw),
                                  COVERAGE_DIFF_SCRIPT=script)
            self.assertEqual(result.returncode, 0, result.stderr)
            key = f"{T.SERVICE_ROOT}/inputs/{pipeline}-{T.SHORT_SHA}"
            if script:
                self.assertEqual(self.fake.object(key), raw.read_bytes())
            else:
                self.assertNotIn(key, self.fake.objects)
                root = f"{T.BUCKET}/{T.SERVICE_ROOT}"
                self.assertEqual(self.fake.uploaded_keys(), [
                    f"{root}/branches/{T.BRANCH_KEY}/index.html",
                    f"{root}/index.html",
                    f"{root}/branches/{T.BRANCH_KEY}/latest/index.html",
                ])
        self.assertIn(b"75.00%", self.fake.object(f"{T.SERVICE_ROOT}/index.html"))

    def test_cli_has_the_flags_the_script_uses(self):
        """The script relies on --endpoint-url and on nothing that s5cmd does not define.

        Steps
        1. Read `s5cmd --help`.
        Expected result: --endpoint-url is defined, a path style flag is not.
        """
        self.assertIn("--endpoint-url value", self.cli_help)
        self.assertIsNone(re.search(r"path-style", self.cli_help))
        self.assertNotIn("path-style", SCRIPT.read_text(encoding="utf-8"))

    def test_virtual_hosted_style_lists_uploads_and_reads_history(self):
        """A virtual-hosted endpoint gets the bucket in Host and only the key in the path."""
        if "S3_ADDRESSING_STYLE" not in self.cli_help:
            self.skipTest("s5cmd does not support S3_ADDRESSING_STYLE")

        # Use the fake server as the HTTP proxy so the client never needs to resolve a bucket subdomain.
        host = "storage.invalid"
        self.s3cfg.write_text(
            S3CFG.format(access=ACCESS_KEY, secret=SECRET_KEY, host=host, region=T.REGION), encoding="utf-8"
        )
        for pipeline in ("100", "101"):
            result = self.publish(
                pipeline, pipeline, S3_ADDRESSING_STYLE="virtual",
                HTTP_PROXY=f"http://{self.fake.host}", NO_PROXY="", no_proxy="",
            )
            self.assertEqual(result.returncode, 0, result.stderr)

        for request in self.fake.requests:
            self.assertEqual(request["headers"]["Host"], f"{T.BUCKET}.{host}")
            self.assertNotIn(T.BUCKET, request["path"])
        self.assertIn(f"{T.SERVICE_ROOT}/index.html", self.fake.uploaded_keys())
        manifest = T.embedded_data(self.fake.object(f"{T.SERVICE_ROOT}/branches/{T.BRANCH_KEY}/index.html").decode())
        self.assertEqual([run["pipeline_id"] for run in manifest["runs"]], ["101", "100"])

    def test_first_run_of_a_service_uploads_the_whole_plan(self):
        """The first run sees an empty prefix, skips the download and uploads the plan.

        Steps
        1. Run publish_s3.sh against the empty fake storage.
        Expected result: exit code 0, one listing, no download, PUT requests for the HTML,
        both dashboards and latest/ last, the bucket addressed in the path.
        """
        result = self.publish("first")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No previous run metadata", result.stdout)
        self.assertEqual(self.fake.methods()[:2], ["HEAD", "GET"])
        self.assertEqual(self.fake.requests[1]["query"].get("prefix"), f"{T.SERVICE_ROOT}/branches/")
        self.assertEqual([m for m in self.fake.methods()[1:] if m not in ("GET", "PUT")], [])
        self.assertEqual(self.fake.methods()[-1], "PUT")
        uploaded = self.fake.uploaded_keys()
        self.assertEqual(len(uploaded), 5)
        run = f"{T.BUCKET}/{T.SERVICE_ROOT}/branches/{T.BRANCH_KEY}/{T.RUN_KEY}"
        self.assertCountEqual(uploaded[:2], [f"{run}/html/index.html", f"{run}/html/index.css"])
        self.assertEqual(uploaded[-1], f"{T.BUCKET}/{T.SERVICE_ROOT}/branches/{T.BRANCH_KEY}/latest/index.html")
        self.assertFalse(any("/manifests/" in key or "/runs/" in key for key in uploaded))
        self.assertIn(f"{T.BUCKET}/{T.SERVICE_ROOT}/index.html", uploaded)
        # The real CLI names the bucket in every error line and the endpoint when it is
        # unreachable: the job log gets the operation and the exit code only.
        self.assertNotIn("failed", result.stdout + result.stderr)
        self.assertIn("Upload finished.", result.stdout)
        self.assertNotIn(T.BUCKET, result.stdout)
        self.assertNotIn(T.BUCKET, result.stderr)
        self.assertNotIn(self.fake.host, result.stdout)
        self.assertNotIn(self.fake.host, result.stderr)
        self.assertNotIn("TESTKEY123", result.stdout + result.stderr)
        self.assertNotIn(SECRET_KEY, result.stdout + result.stderr)

    def test_second_run_downloads_the_history_and_signs_with_the_complete_secret_key(self):
        """A later run reads the metadata uploaded before; the key with "=" is used as a whole.

        Steps
        1. Publish run 482991.
        2. Publish run 482992 of the same branch.
        Expected result: the second run downloads the metadata of the first one, its
        branch manifest lists both runs, every signed request verifies with the complete
        secret key and fails to verify with the key cut at the first "=".
        """
        first = self.publish("first")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.fake.requests.clear()

        second = self.publish("second", pipeline_id="482992")

        self.assertEqual(second.returncode, 0, second.stderr)
        # Regardless of the history length, s5cmd reads only the two dashboards.
        keys = [f"/{T.BUCKET}/{T.SERVICE_ROOT}/{path}" for path in
                ("index.html", f"branches/{T.BRANCH_KEY}/index.html")]
        reads = [(r["method"], r["path"]) for r in self.fake.requests if r["method"] != "PUT"]
        self.assertEqual(reads, [(method, key) for key in keys for method in ("HEAD", "GET")])
        manifest = T.embedded_data(self.fake.object(f"{T.SERVICE_ROOT}/branches/{T.BRANCH_KEY}/index.html").decode())
        self.assertEqual([run["run_key"] for run in manifest["runs"]], ["482992-a1b2c3d4", T.RUN_KEY])
        signed = [request for request in self.fake.requests if "Authorization" in request["headers"]]
        self.assertGreater(len(signed), 5)
        self.assertEqual([r for r in signed if not request_is_signed_with(r, SECRET_KEY, T.REGION)], [])
        self.assertEqual([r for r in signed if request_is_signed_with(r, SECRET_KEY.split("=")[0], T.REGION)], [])
        self.assertNotIn(T.BUCKET, second.stdout + second.stderr)
        self.assertNotIn(self.fake.host, second.stdout + second.stderr)

    def test_upgrade_preserves_old_links_and_next_job_reads_only_indexes(self):
        row = T.legacy_manifest("100", branch="master", coverage=91.0)
        root = T.SERVICE_ROOT
        key = row["branch_key"]
        old_dashboard = b'<table id="summary-table"></table></body></html>'
        self.fake.objects[f"{root}/index.html"] = old_dashboard
        self.fake.objects[f"{root}/branches/{key}/index.html"] = b'<table id="history-table"></table></body></html>'
        self.fake.objects[f"{root}/manifests/runs/{row['run_key']}.json"] = json.dumps(row).encode()
        first = self.publish("upgrade", "101")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn(b"91.00% (#100)", self.fake.object(f"{root}/index.html"))
        self.assertIn(f"branches/{key}/runs/{row['run_key']}/html/index.html".encode(),
                      self.fake.object(f"{root}/index.html"))
        self.assertFalse(any("/manifests/" in k for k in self.fake.uploaded_keys()))

        self.fake.requests.clear()
        second = self.publish("after", "102", COVERAGE_BRANCH="master")
        self.assertEqual(second.returncode, 0, second.stderr)
        page = self.fake.object(f"{root}/branches/{key}/index.html").decode()
        self.assertIn(f"href='runs/{row['run_key']}/html/index.html'", page)
        self.assertIn(f"href='102-{T.SHORT_SHA}/html/index.html'", page)
        self.assertEqual([r["pipeline_id"] for r in T.embedded_data(page)["runs"]], ["102", "100"])
        self.assertEqual(self.fake.methods().count("GET"), 2)
        self.assertFalse(any("/manifests/" in r["path"] or "list-type" in r["query"] for r in self.fake.requests))

    def test_interrupted_migration_preserves_already_published_branch(self):
        root = T.SERVICE_ROOT
        self.assertEqual(self.publish("first", "100").returncode, 0)
        # Simulate a failure after writing the branch but before updating the dashboard.
        self.fake.objects[f"{root}/index.html"] = b'<table id="summary-table"></table></body></html>'
        row = T.legacy_manifest("99")
        self.fake.objects[f"{root}/manifests/runs/99-{T.SHORT_SHA}.json"] = json.dumps(row).encode()
        result = self.publish("retry", "101", COVERAGE_BRANCH="master")
        self.assertEqual(result.returncode, 0, result.stderr)
        entries = T.embedded_data(self.fake.object(f"{root}/index.html").decode())["branches"]
        self.assertEqual([row["pipeline_id"] for row in entries], ["100", "101"])

    def test_missing_service_page_recovers_from_branch_pages(self):
        self.assertEqual(self.publish("before", "100").returncode, 0)
        del self.fake.objects[f"{T.SERVICE_ROOT}/index.html"]
        result = self.publish("rebuild", "101", COVERAGE_BRANCH="master")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = T.embedded_data(self.fake.object(f"{T.SERVICE_ROOT}/index.html").decode())
        self.assertEqual([row["branch"] for row in data["branches"]], [T.BRANCH, "master"])

    def test_invalid_or_missing_history_never_overwrites_known_branch(self):
        self.assertEqual(self.publish("initial", "100").returncode, 0)
        key = f"{T.SERVICE_ROOT}/branches/{T.BRANCH_KEY}/index.html"
        for name, body in [("truncated", b"<html>"), ("missing", None)]:
            if body is None:
                del self.fake.objects[key]
            else:
                self.fake.objects[key] = body
            self.fake.requests.clear()
            result = self.publish(name, "101")
            self.assertEqual(result.returncode, 1)
            self.assertIn("refusing to overwrite", result.stderr)
            self.assertEqual(self.fake.uploaded_keys(), [])

    def test_failed_listing_stops_the_job_before_any_upload(self):
        """A listing refused by the storage stops the job with nothing uploaded.

        Steps
        1. Run publish_s3.sh while the fake storage answers 403 to the listing.
        Expected result: exit code 1, the job log names the failed listing with the exit
        code and carries no word of the s5cmd message, no PUT request.
        """
        self.fake.fail_listing = True

        result = self.publish("denied")

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: cannot list branches, s5cmd exit code 1", result.stderr)
        self.assertNotIn("AccessDenied", result.stderr)
        self.assertNotIn(T.BUCKET, result.stdout + result.stderr)
        self.assertNotIn(self.fake.host, result.stdout + result.stderr)
        self.assertEqual(self.fake.uploaded_keys(), [])

    def test_unreachable_endpoint_leaves_no_address_in_the_job_log(self):
        """The message of s5cmd for an unreachable endpoint names the host and the bucket.

        Steps
        1. Run publish_s3.sh while the endpoint of the s3cfg is a closed port.
        Expected result: exit code 1, the job log names the failed index download, without the
        endpoint and without the bucket.
        """
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            closed_endpoint = f"127.0.0.1:{probe.getsockname()[1]}"
        self.s3cfg.write_text(
            S3CFG.format(access=ACCESS_KEY, secret=SECRET_KEY, host=closed_endpoint, region=T.REGION),
            encoding="utf-8",
        )

        result = self.publish("unreachable")

        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR: cannot download index.html", result.stderr)
        self.assertNotIn(closed_endpoint, result.stdout)
        self.assertNotIn(closed_endpoint, result.stderr)
        self.assertNotIn(T.BUCKET, result.stdout)
        self.assertNotIn(T.BUCKET, result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
