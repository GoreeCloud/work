#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Runs one private trial of Work on a server with Docker Compose. See docs/PRIVATE-TRIAL.md.

Needs only Python. It never prints a secret, never publishes a port and never replaces a secret or a backup.
"""
import argparse
import datetime
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "engines/project"
HEALTH = ("import os,urllib.request as u;h,p=os.environ['WORK_BIND'].split(':');"
          "r=u.build_opener(u.ProxyHandler({})).open(u.Request(f'http://{h}:{p}/sign-in/',headers={'Host':os.environ['WORK_HOST'],'X-Forwarded-Proto':'https'}),timeout=8);"
          "raise SystemExit(r.status!=200)")
NAME = re.compile(r"[a-z][a-z0-9-]{2,40}")
os.umask(0o077)


def fail(text):
    sys.exit("work: " + text)


def run(*command, env=None, check=True, quiet=False, stdin=None):
    done = subprocess.run([str(part) for part in command], env={**os.environ, **(env or {})}, text=True, input=stdin,
                          stdout=subprocess.PIPE if quiet else None, stderr=subprocess.PIPE if quiet else None)
    if check and done.returncode:
        fail(f"{' '.join(str(part) for part in command[:4])} … did not work" + (f": {done.stderr.strip()[-600:]}" if quiet else ""))
    return (done.stdout or "").strip() if check else done


class Trial:
    """One installation: its folder, its name in Docker, and its settings."""

    def __init__(self, state):
        self.state = Path(state).expanduser().resolve()
        try:
            self.settings = json.loads((self.state / "settings.json").read_text())
        except OSError:
            fail(f"nothing is prepared in {self.state}")
        self.project = self.settings["project"]
        self.backups = self.state / "backups"

    def env(self, **changes):
        made = {**self.settings["compose"], "WORK_STATE": str(self.state), "WORK_BACKUPS": str(self.backups), "WORK_HEALTH": HEALTH,
                "WORK_USER": f"{os.getuid()}:{os.getgid()}", **changes}
        made.setdefault("WORK_IMAGE", "not-built-yet")
        return made

    def compose(self, *arguments, **options):
        return run("docker", "compose", "--project-name", self.project, "--project-directory", HERE, "--file", HERE / "compose.yaml",
                   *arguments, env=self.env(**options.pop("env", {})), **options)

    def tool(self, *arguments, **options):
        return self.compose("run", "--rm", "--quiet-pull", "tool", *arguments, **options)

    def save(self):
        fresh = self.state / "settings.json.new"
        fresh.write_text(json.dumps(self.settings, indent=2) + "\n")
        fresh.replace(self.state / "settings.json")


def secret(path, text=None):
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        file.write(text or secrets.token_urlsafe(48))


def folders(state):
    for name in ("", "secrets", "secrets-of-database", "database", "socket", "backups"):
        (state / name).mkdir(mode=0o700, parents=True, exist_ok=True)


def prepare(args):
    state = Path(args.state).expanduser().resolve()
    if (state / "settings.json").exists():
        fail(f"{state} is in use already")
    if not NAME.fullmatch(args.project) or not NAME.fullmatch(args.client):
        fail("--project and --client are short names in small letters")
    if os.getuid() == 0:
        fail("run this as the ordinary account that looks after Work, not as root")
    folders(state)
    for name in ("secret_key", "database_password"):
        secret(state / "secrets" / name)
    secret(state / "secrets-of-database/admin_password")
    secret(state / "secrets-of-database/database_password", (state / "secrets/database_password").read_text())
    ingress = f"{args.project}-ingress"
    if run("docker", "network", "inspect", ingress, check=False, quiet=True).returncode:
        run("docker", "network", "create", "--internal", "--label", f"owner={args.project}", ingress, quiet=True)
    found = json.loads(run("docker", "network", "inspect", ingress, quiet=True))[0]
    if not found["Internal"]:
        fail(f"the network {ingress} leads to the internet")
    trial = {"project": args.project, "compose": {
        "WORK_HOST": args.host, "WORK_IDENTITY_ISSUER": args.issuer, "WORK_IDENTITY_CLIENT": args.client, "WORK_IDENTITY_ACCOUNT_URL": args.account_page,
        "WORK_IDENTITY_NETWORK": args.identity_network, "WORK_INGRESS": ingress, "WORK_ALIAS": f"{args.project}-web",
        "WORK_PROXIES": ",".join(part["Subnet"] for part in found["IPAM"]["Config"])}}
    (state / "settings.json").write_text(json.dumps(trial, indent=2) + "\n")
    print(f"Prepared in {state}. Next: build, key, start.")


def build(args):
    trial = Trial(args.state)
    revision = run("git", "-C", SOURCE, "rev-parse", "HEAD", quiet=True)
    if run("git", "-C", SOURCE, "status", "--porcelain", "--", ".", HERE, quiet=True) and not args.changed:
        fail("the source has changes that are not committed")
    image = f"{trial.project}:{revision[:12]}{'-changed' if args.changed else ''}"
    run("docker", "build", "--pull", "--file", HERE / "Containerfile", "--build-arg", f"REVISION={revision}", "--tag", image, SOURCE)
    if (old := trial.settings["compose"].get("WORK_IMAGE")) != image and old:
        trial.settings["before"] = old
    trial.settings["compose"]["WORK_IMAGE"] = image
    trial.save()
    print(f"Built {image}.")


def key(args):
    """Work's key for Identity. Prints the public half only."""
    trial = Trial(args.state)
    path = trial.state / "secrets/client.key"
    code = "import json,sys;sys.path.insert(0,'/work')\nfrom work_identity import client_key as k\n"
    code += "print(json.dumps(k.public_keys(k.load('/keys/client.key')) if sys.argv[1]=='old' else k.create('/keys/client.key')))"
    print(run("docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
              "--user", f"{os.getuid()}:{os.getgid()}", "--volume", f"{path.parent}:/keys", trial.env()["WORK_IMAGE"],
              "python", "-I", "-c", code, "old" if path.exists() else "new", quiet=True))


def start(args):
    trial = Trial(args.state)
    if not (trial.state / "secrets/client.key").exists():
        fail("make the key first: key")
    trial.compose("up", "--detach", "--wait", "database")
    trial.tool("migrate", "--noinput", "--verbosity", "0")
    trial.compose("up", "--detach", "--wait", "web")
    print("Work is running." + ("" if joined(trial) else f" The web server has not joined {trial.settings['compose']['WORK_INGRESS']} yet."))


def joined(trial):
    """Whether something other than Work is on Work's own network: the web server."""
    found = json.loads(run("docker", "network", "inspect", trial.settings["compose"]["WORK_INGRESS"], quiet=True))[0]
    return any(not item["Name"].startswith(trial.project + "-") for item in found["Containers"].values())


def stop(args):
    Trial(args.state).compose("stop")


def manage(args):
    """One of Work's own commands, such as: manage work_identity_admission people"""
    Trial(args.state).tool(*args.words)


def backup(args):
    trial = Trial(args.state)
    name = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    trial.tool("work_backup", "create", f"/backups/{name}")
    trial.tool("work_backup", "verify", f"/backups/{name}")
    print(f"Saved in {trial.backups / name}. It is not encrypted.")


def _chosen(trial, name):
    if Path(name).name != name or not (trial.backups / name / "manifest.json").is_file():
        fail("name one backup: " + ", ".join(sorted(path.name for path in trial.backups.iterdir())))
    return name


def rehearse(args):
    """Load a backup into a database of its own, compare it, and throw that database away. The running Work is not touched."""
    trial = Trial(args.state)
    name = _chosen(trial, args.backup)
    with tempfile.TemporaryDirectory(prefix=".rehearsal-", dir=trial.state) as folder:
        copy = Trial.__new__(Trial)
        copy.state, copy.settings, copy.project, copy.backups = Path(folder), trial.settings, trial.project + "-rehearsal", trial.backups
        folders(copy.state)
        for part in ("secrets", "secrets-of-database"):
            shutil.copytree(trial.state / part, copy.state / part, dirs_exist_ok=True)
        try:
            copy.compose("up", "--detach", "--wait", "database", quiet=True)
            copy.tool("work_backup", "restore", f"/backups/{name}")
        finally:
            copy.compose("down", "--volumes", "--timeout", "20", quiet=True, check=False)
    print("The backup can be restored. The copy is gone.")


def restore(args):
    trial = Trial(args.state)
    name = _chosen(trial, args.backup)
    if args.confirm != trial.settings["compose"]["WORK_HOST"]:
        fail("this replaces everything in Work. Repeat the host name after --confirm")
    trial.compose("down", "--timeout", "30")
    aside = trial.state / f"database-before-{datetime.datetime.now(datetime.timezone.utc):%Y%m%dT%H%M%SZ}"
    (trial.state / "database").rename(aside)
    folders(trial.state)
    trial.compose("up", "--detach", "--wait", "database")
    trial.tool("work_backup", "restore", f"/backups/{name}")
    trial.compose("up", "--detach", "--wait", "web")
    print(f"Restored. Let people in again: manage work_identity_admission admit. The earlier database is in {aside}.")


def check(args):
    """Say what is running and whether it is as it should be."""
    trial, wrong = Trial(args.state), []
    rows = [json.loads(line) for line in trial.compose("ps", "--all", "--format", "json", quiet=True).splitlines()]
    health = {row["Service"]: row.get("Health") for row in rows}
    for service in ("database", "web"):
        if health.get(service) != "healthy":
            wrong.append(f"{service} is {health.get(service) or 'not running'}")
    for row in rows:
        found = json.loads(run("docker", "inspect", row["ID"], quiet=True))[0]
        host = found["HostConfig"]
        if host["PortBindings"] or not host["ReadonlyRootfs"] or host["CapDrop"] != ["ALL"] or host["Privileged"] or found["Config"]["User"] in ("", "0", "root"):
            wrong.append(f"{row['Service']} has more rights than it should")
    for path in [trial.state, *trial.state.glob("secrets*"), *trial.state.glob("secrets*/*")]:
        if path.stat().st_mode & 0o077:
            wrong.append(f"{path.name} can be read by other accounts")
    print("\n".join(wrong) or "As it should be.")
    if not joined(trial):
        print("The web server has not joined yet.")
    raise SystemExit(bool(wrong))


def remove(args):
    """Take the trial away: containers, network, images and the folder with its database, secrets and backups."""
    trial = Trial(args.state)
    if args.confirm != trial.settings["compose"]["WORK_HOST"]:
        fail("this deletes the trial with everything in it. Repeat the host name after --confirm")
    if joined(trial):
        fail(f"let the web server leave {trial.settings['compose']['WORK_INGRESS']} first")
    trial.compose("down", "--timeout", "30")
    run("docker", "network", "rm", trial.settings["compose"]["WORK_INGRESS"], quiet=True)
    for image in {trial.settings["compose"].get("WORK_IMAGE"), trial.settings.get("before")} - {None}:
        run("docker", "image", "rm", image, quiet=True, check=False)
    if args.keep_backups:
        for path in trial.state.iterdir():
            if path != trial.backups:
                shutil.rmtree(path) if path.is_dir() else path.unlink()
    else:
        shutil.rmtree(trial.state)
    print("The trial is gone." + (f" Its backups are in {trial.backups}." if args.keep_backups else ""))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", default="~/.local/share/goreecloud/work-trial", help="the trial's own folder")
    actions = parser.add_subparsers(dest="action", required=True)
    made = actions.add_parser("prepare", help="make the folder, the secrets and the network")
    made.add_argument("--host", required=True)
    made.add_argument("--issuer", required=True)
    made.add_argument("--account-page", default="")
    made.add_argument("--client", default="work-web")
    made.add_argument("--project", default="goreecloud-work-trial")
    made.add_argument("--identity-network", default="goreecloud-identity-services")
    actions.add_parser("build", help="build the image from this source").add_argument("--changed", action="store_true", help="allow changes that are not committed")
    for name, text in (("key", "make Work's key for Identity and show the public half"), ("start", "start or update Work"), ("stop", "stop Work"),
                       ("backup", "save everything in a new folder"), ("check", "say whether it runs as it should")):
        actions.add_parser(name, help=text)
    actions.add_parser("manage", help="run one of Work's own commands").add_argument("words", nargs=argparse.REMAINDER)
    for name, text in (("rehearse", "try a backup in a throwaway database"), ("restore", "replace everything with a backup")):
        made = actions.add_parser(name, help=text)
        made.add_argument("backup")
        if name == "restore":
            made.add_argument("--confirm", default="")
    made = actions.add_parser("remove", help="take the trial away")
    made.add_argument("--confirm", default="")
    made.add_argument("--keep-backups", action="store_true")
    args = parser.parse_args()
    globals()[args.action](args)


if __name__ == "__main__":
    main()
