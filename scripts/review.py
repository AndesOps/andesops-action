"""Run the AndesOps engine and publish the review.

The analysis stays offline. Only this script uses the network, and only to write the
review as a comment through the GitHub API.
"""

import contextlib
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

# The folder that fetch_engine.sh prepared.
sys.path.insert(0, os.environ["ANDESOPS_ENGINE"])

from andesops.cli import main as andesops  # noqa: E402
from andesops.output.markdown import render  # noqa: E402

MAX_COMMENT = 60_000  # GitHub rejects comments above 65,536 characters.
FIND = """query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) { pullRequest(number: $number) {
    comments(last: 100) { nodes { databaseId body viewerDidAuthor } } } } }"""


class InputError(Exception):
    """An invalid action input."""


class RequestError(Exception):
    """GitHub rejected a request; the argument is the HTTP status."""


def flag(name, value):
    if value not in ("true", "false"):
        raise InputError(f"{name} must be true or false.")
    return value == "true"


def arguments(env):
    """Build the command from the inputs; values never become separate options."""
    plan = env.get("ANDESOPS_PLAN", "")
    if not plan:
        raise InputError("plan is required.")
    args = ["scan", "--risk", f"--plan={plan}"]
    if policy := env.get("ANDESOPS_POLICY", ""):
        args.append(f"--policy={policy}")
    if fail_on := env.get("ANDESOPS_FAIL_ON", ""):
        if fail_on not in ("high", "medium"):
            raise InputError("fail-on must be high or medium.")
        args.append(f"--fail-on={fail_on}")
    if flag("include-addresses", env.get("ANDESOPS_ADDRESSES", "false")):
        args.append("--include-addresses")
    if flag("opentofu", env.get("ANDESOPS_OPENTOFU", "false")):
        args.append("--opentofu")
    return args


def review(args, name):
    """Return the exit code, the report or None, and the review as Markdown."""
    out, error = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(error):
        code = andesops(args)
    title = f"AndesOps ({name})" if name else "AndesOps"
    if not out.getvalue():
        return code, None, f"## {title}: not reviewed\n\n{error.getvalue().strip()}\n"
    report = json.loads(out.getvalue())
    for limit in (50, 20, 5, 0):
        text = render(report, title=title, max_items=limit)
        if len(text) <= MAX_COMMENT:
            break
    return code, report, text


def request(url, token, method, body):
    call = urllib.request.Request(url, json.dumps(body).encode(), method=method, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "Content-Type": "application/json", "User-Agent": "andesops-action"})
    try:
        with urllib.request.urlopen(call, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        # The body can repeat the request, so only the status is kept.
        with error:
            raise RequestError(error.code) from None


def pull_request(env):
    try:
        event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
        return int(event["pull_request"]["number"])
    except (KeyError, OSError, TypeError, ValueError):
        return None


def publish(env, number, name, text):
    """Update the previous review written with this token, or add the first one."""
    marker = f"<!-- andesops-review:{name} -->"
    token, repository = env["ANDESOPS_TOKEN"], env["GITHUB_REPOSITORY"]
    owner, repo = repository.split("/")
    found = request(env["GITHUB_GRAPHQL_URL"], token, "POST", {
        "query": FIND, "variables": {"owner": owner, "repo": repo, "number": number}})
    comments = found["data"]["repository"]["pullRequest"]["comments"]["nodes"]
    previous = [item["databaseId"] for item in comments
                if item["viewerDidAuthor"] and item["body"].startswith(marker)]
    base = f"{env['GITHUB_API_URL']}/repos/{repository}/issues"
    body = {"body": f"{marker}\n{text}"}
    if previous:
        request(f"{base}/comments/{previous[-1]}", token, "PATCH", body)
    else:
        request(f"{base}/{number}/comments", token, "POST", body)


def append(path, text):
    if path:
        with open(path, "a", encoding="utf-8") as target:
            target.write(text)


def main(env):
    try:
        name = env.get("ANDESOPS_NAME", "")
        if not re.fullmatch(r"[A-Za-z0-9 ._/]{0,60}", name):
            raise InputError("name can have up to 60 letters, digits, spaces and . _ /")
        comment = flag("comment", env.get("ANDESOPS_COMMENT", "true"))
        args = arguments(env)
    except InputError as error:
        print(f"::error title=AndesOps::{error}")
        return 3
    code, report, text = review(args, name)
    risk = report["risk_assessment"] if report else {}
    append(env.get("GITHUB_OUTPUT"), f"attention={risk.get('overall_attention', '')}\n"
           f"decision={report['decision'] if report else 'invalid'}\n")
    append(env.get("GITHUB_STEP_SUMMARY"), text + "\n")
    print(f"AndesOps finished with exit code {code}; the review is in the job summary.")
    number = pull_request(env)
    if comment and number is not None:
        try:
            publish(env, number, name, text)
        except (RequestError, KeyError, OSError, TypeError, ValueError) as error:
            # The review must not depend on the comment.
            status = error if isinstance(error, RequestError) else type(error).__name__
            print("::warning title=AndesOps::The review could not be written as a comment "
                  f"({status}). It needs the permission pull-requests: write, which pull "
                  "requests from forks do not have.")
    if code:
        print("::error title=AndesOps::" + (
            "The selected policy blocked this plan." if code == 2
            else "The plan or the policy could not be fully analyzed."))
    return code


if __name__ == "__main__":
    raise SystemExit(main(os.environ))
