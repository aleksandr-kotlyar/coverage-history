"""Remove intermediate publisher images after a release. Preview unless --apply is set."""

import argparse
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import time
from urllib.request import Request, urlopen


VERSION = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
SHA = re.compile(r"[0-9a-f]{40}")


def release_scope(tag):
    # A shallow CI checkout need not contain master or any earlier tags.
    refs = subprocess.check_output(
        ["git", "ls-remote", "origin", "refs/heads/master", "refs/tags/v*"], text=True
    )
    commits = {ref: sha for sha, ref in map(str.split, refs.splitlines())}
    master = commits["refs/heads/master"]
    releases = {}
    for ref, sha in commits.items():
        name = ref.removeprefix("refs/tags/")
        if VERSION.fullmatch(name):
            releases[name] = commits.get(ref + "^{}", sha)  # Peel annotated tags.
    sha, timestamp = subprocess.check_output(
        ["git", "log", "-1", "--format=%H %ct"], text=True
    ).split()
    if releases.get(tag) != sha:
        raise ValueError(f"{tag} does not point to the checked-out release")
    # Retrying an old release must not move the cutoff forward.
    return sha, {master, *releases.values()}, datetime.fromtimestamp(int(timestamp), timezone.utc)


def request(url, headers, method="GET"):
    with urlopen(Request(url, headers=headers, method=method), timeout=30) as response:
        if method == "GET":
            return json.load(response)


def pages(url, headers):
    page = 1
    while True:
        items = request(f"{url}?per_page=100&page={page}", headers)
        yield from items
        if len(items) < 100:
            return
        page += 1


def candidate(tags, protected):
    # GHCR deletes a whole version. Untagged entries can be live platform
    # manifests, and any non-SHA alias (including master) must survive.
    return bool(tags) and all(SHA.fullmatch(t) and t not in protected for t in tags)


def ghcr_images(headers, release, sha, protected, cutoff):
    owner, package = os.environ["GITHUB_REPOSITORY"].split("/")
    url = f"https://api.github.com/users/{owner}/packages/container/{package}/versions"
    # The release event can arrive before the tag push finishes building.
    deadline = time.monotonic() + 600
    while True:
        versions = list(pages(url, headers))
        if any({release, sha}.issubset(v["metadata"]["container"]["tags"]) for v in versions):
            break
        if time.monotonic() >= deadline:
            raise RuntimeError(f"No GHCR image for {release} at {sha}")
        time.sleep(20)

    for version in versions:
        tags = version["metadata"]["container"]["tags"]
        if candidate(tags, protected) and datetime.fromisoformat(version["created_at"]) < cutoff:
            yield f"{url}/{version['id']}", tags


def gitlab_images(headers, sha, protected, cutoff):
    url = f"{os.environ['CI_API_V4_URL']}/projects/{os.environ['CI_PROJECT_ID']}/registry/repositories"
    (repo,) = (r for r in pages(url, headers) if r["location"] == os.environ["CI_REGISTRY_IMAGE"])
    url = f"{url}/{repo['id']}/tags"
    tags = {t["name"] for t in pages(url, headers)}
    if sha not in tags:
        raise RuntimeError(f"No GitLab image for {sha}")
    for tag in sorted(tags):
        if candidate([tag], protected):
            image = request(f"{url}/{tag}", headers)
            if datetime.fromisoformat(image["created_at"]) < cutoff:
                yield f"{url}/{tag}", [tag]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", choices=["ghcr", "gitlab"])
    parser.add_argument("release")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    sha, protected, cutoff = release_scope(args.release)
    if args.registry == "ghcr":
        headers = {"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"]}
        images = ghcr_images(headers, args.release, sha, protected, cutoff)
    else:
        headers = {"JOB-TOKEN": os.environ["CI_JOB_TOKEN"]}
        images = gitlab_images(headers, sha, protected, cutoff)

    # Finish pagination and validation before deleting anything.
    plan = list(images)
    if plan and args.apply:
        # A new tag or master may have appeared while waiting for the image.
        _, current, _ = release_scope(args.release)
        plan = [(url, tags) for url, tags in plan if current.isdisjoint(tags)]
    print(f"{args.registry}: {len(plan)} intermediate images before {cutoff.isoformat()}")
    for url, tags in plan:
        print("Deleting" if args.apply else "Would delete", *tags, flush=True)
        if args.apply:
            request(url, headers, "DELETE")


if __name__ == "__main__":
    main()
