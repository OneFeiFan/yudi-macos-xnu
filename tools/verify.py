#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Local change planning and source checks. Never push, install or remove files."""
import argparse
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CATALOG = "manifests/components.json"
INPUTS = "manifests/source-inputs.json"
EXPORT = runpy.run_path(str(ROOT / "tools/export-source.py"))
STATES = {"active", "dependency", "experiment", "retiring", "retired"}
# Only these bounded, local tests are executable. The manifest contains no commands.
CHECKS = {
    "capture": ("tests/test_rec_host_capture.py", "tools/guest-tests/accept/record-rec.py",
                "tools/guest-tests/accept/watch-rec.sh"),
    "pair": ("tests/test_gpu_native_rec.py", "tools/gpu-native/launch/verify-rec.py"),
    "management": ("tests/test_verify.py", "tools/verify.py", "tools/export-source.py",
                   CATALOG, INPUTS),
}


# Local routes are deliberately independent of the user-supplied catalog.
BRANCHES = {"main": "codex/gpu-b13-source", "kernel": "codex/yudi-fki-rec", "fox": "codex/yudi-macos"}


def git(*args, root=None):
    return subprocess.check_output(["git", "--no-optional-locks", "-c", "protocol.allow=never", *args],
                                   cwd=root or ROOT)


def commit(name, root=None):
    return git("rev-parse", "--verify", "--end-of-options", name + "^{commit}", root=root).decode().strip()


def paths(*args, root=None):
    return set(filter(None, git(*args, root=root).decode().split("\0")))


def identify(repo, root, detached=False):
    if (not (root / ".git").exists() or
            Path(git("rev-parse", "--show-toplevel", root=root).decode().strip()).resolve() != root):
        raise ValueError(f"{repo} 需要独立的 Git 工作区 {root}")
    branch = git("branch", "--show-current", root=root).decode().strip()
    if branch != BRANCHES[repo] and not (detached and not branch):
        raise ValueError(f"{repo} 只读 {BRANCHES[repo]}，实际为 {branch or 'detached HEAD'}。未切换分支")
    return branch or "detached HEAD"


def revision(name, root, branch, head):
    if not name or name == "HEAD":
        return head
    # Reject a named Android upstream or branch even at a shared commit.
    rev = commit(name, root)
    ref = git("rev-parse", "--symbolic-full-name", "--verify", "--end-of-options", name,
              root=root).decode().strip()
    if ref.startswith(("refs/heads/", "refs/remotes/")) and (
            ref != "refs/heads/" + branch and not re.fullmatch(r"refs/remotes/[^/]+/" + re.escape(branch), ref)):
        raise ValueError("不属于当前 macOS 分支 " + ref)
    if subprocess.run(["git", "--no-optional-locks", "-c", "protocol.allow=never", "merge-base",
                       "--is-ancestor", rev, head], cwd=root).returncode:
        raise ValueError(f"{name} 不在所选提交的历史中，请确认同步范围")
    return rev


def safe_path(name):
    p = PurePosixPath(name)
    return (bool(p.parts) and not p.is_absolute() and ".." not in p.parts
            and str(p) == name and "\\" not in name and "\n" not in name)


def catalog(raw):
    nodes = raw["components"]
    if raw["schema"] != 1 or not isinstance(nodes, dict) or not nodes:
        raise ValueError("组件清单格式错误")
    for key, item in nodes.items():
        state = item["state"]
        if state not in STATES or not item["label"]:
            raise ValueError("未知状态或缺少组件名 " + key)
        for field in ("required", "absent", "watch", "needs", "checks"):
            seq = item.get(field, [])
            if not isinstance(seq, list) or not all(isinstance(s, str) and s for s in seq):
                raise ValueError(key + " 格式错误 " + field)
        for field in ("required", "absent", "watch"):
            if not all(safe_path(p) for p in item.get(field, [])):
                raise ValueError(key + " 路径无效")
        if any(re.search(r"[?*\[]", p) for p in item.get("required", []) + item.get("absent", [])):
            raise ValueError(key + " 具体路径不能含通配符")
        if state == "retired":
            if not item.get("absent") or any(item.get(k) for k in ("required", "needs", "checks", "watch")):
                raise ValueError(key + " 必须明确退出的旧入口")
        elif not item.get("required") or item.get("absent"):
            raise ValueError(key + " 需要实际入口")
        if state in {"dependency", "retiring", "experiment"} and not item.get("until"):
            raise ValueError(key + " 缺少复核条件")
        targets = list(item.get("needs", []))
        if state in {"retired", "retiring"}:
            targets.append(item["replacement"])
        for target in targets:
            if (target == key or target not in nodes or nodes[target]["state"] == "retired"
                    or (state != "experiment" and nodes[target]["state"] == "experiment")):
                raise ValueError(f"{key} 依赖或替代关系无效 {target}")
        if set(item.get("checks", [])) - CHECKS.keys():
            raise ValueError(key + " 未登记的检查项")
    done = set()
    while len(done) < len(nodes):
        more = {k for k, v in nodes.items() if set(v.get("needs", [])) <= done} - done
        if not more:
            raise ValueError("循环依赖 " + ", ".join(sorted(nodes.keys() - done)))
        done.update(more)
    return nodes


def inspect_entries(nodes, files):
    problems = []
    for key, item in nodes.items():
        for name in sorted(set(item.get("required", [])) - files):
            problems.append(f"{key} 缺少 {name}")
        for old in item.get("absent", []):
            for name in sorted(p for p in files if p == old or p.startswith(old + "/")):
                problems.append(f"{key} 已退役入口重新出现 {name}")
    return problems


def impact(nodes, delta, documents=()):
    direct, unknown, docs = set(), [], []
    for name in sorted(delta):
        owners = {k for k, v in nodes.items() if name in v.get("required", [])
                  or any(fnmatchcase(name, pattern) for pattern in v.get("watch", []))
                  or any(name == old or name.startswith(old + "/") for old in v.get("absent", []))}
        if owners:
            direct.update(owners)
        elif name in documents:
            docs.append(name)
        else:
            unknown.append(name)
    all_nodes = set(dependents(nodes, direct))
    return dict(direct=sorted(direct), downstream=sorted(all_nodes - direct),
                review=unknown, docs=docs,
                checks=sorted({c for k in all_nodes for c in nodes[k].get("checks", [])}))


def inventory_problems(recipe, files):
    """Worktree preview. The original exporter remains authoritative for commits."""
    groups = recipe["groups"]
    if recipe.get("schema") != 1 or not groups or not all(groups.values()):
        raise ValueError("源码清单格式无效")
    listed = set().union(*groups.values())
    roots = tuple(d + "/" for d in recipe["complete_trees"])
    issues = ["清单仍引用 " + p for p in sorted(listed - files)]
    for name in sorted(files):
        p = PurePosixPath(name)
        if (not safe_path(name) or p.suffix.lower() in EXPORT["PRIVATE"]
                or set(p.parts) & {"private", "identity", "inputs"} or
                p.name in {".env", "session.json"} or p.name.startswith(".env.")):
            issues.append("禁止导出路径 " + name)
        if name.startswith(roots) and name not in listed:
            issues.append("未列入源码清单 " + name)
    return issues


def references(deleted, files, read):
    """Check concrete repository paths and sibling references in surviving scripts."""
    if not deleted:
        return []
    hits = []
    names = {PurePosixPath(n).name for n in deleted}
    pattern = re.compile(r"(?<![\w./-])(?:tools|source|tests|manifests|vendor|docs|patches|macos)/[\w./+-]+")
    sibling = re.compile(r"(?:\$(?:here|HERE|self|\{here\}|\{HERE\})/|(?:HERE|SELF)\s*/\s*['\"])([\w.+/-]+)")
    for name in sorted(files):
        if not name.endswith((".sh", ".sh.in", ".py", ".yml", ".yaml")):
            continue
        data = read(name)
        if not any(n in data for n in names):
            continue
        for i, line in enumerate(data.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            links = set(pattern.findall(line))
            links.update(str(PurePosixPath(name).parent / s) for s in sibling.findall(line))
            for link in sorted(links & deleted):
                hits.append(f"{name}:{i} → {link}")
    return hits


def reviews(config, files, read):
    result = []
    for item in config.get("review_groups", []):
        if not item["reason"] or not item["callers"] or not item["removed"]:
            raise ValueError("待复核项缺少范围或退出说明")
        if not all(safe_path(p) for p in item["callers"] + item["removed"]):
            raise ValueError("待复核路径无效")
        hits = references(set(item["removed"]) - files, set(item["callers"]) & files, read)
        result.append(dict(reason=item["reason"], hits=hits))
    return result


def snapshot(rev, base, root=None, managed=None):
    # No checkout, stash, staging or working tree cleanup. A commit uses only its Git blobs.
    root = root or ROOT
    if rev:
        files = paths("ls-tree", "-r", "-z", "--name-only", rev, root=root)
        def read(name):
            return git("show", rev + ":" + name, root=root).decode("utf-8", "replace")
        untracked = set()
    else:
        def read(name):
            f = root / name
            if not safe_path(name) or f.resolve() != f:
                raise ValueError("拒绝读取符号链接 " + name)
            return f.read_text(encoding="utf-8", errors="replace")
        if managed is None:
            managed = [".github", "docs", "manifests", "source", "tests", "tools", "vendor"]
        untracked = paths("ls-files", "-z", "--others", "--exclude-standard", "--", *managed, root=root)
        tracked = paths("ls-files", "-z", "--cached", root=root)
        files = (tracked - paths("ls-files", "-z", "--deleted", root=root)) | untracked
    delta = paths("diff", "--no-ext-diff", "--no-renames", "--ignore-submodules=dirty",
                  "--name-only", "-z", base, *([rev] if rev else []), "--", root=root) | untracked
    return files, read, delta, untracked


def signature(key):
    """Cache offline checks only. A passing check never stands for a deployable build."""
    digest = hashlib.sha256()
    digest.update(repr((key, sys.version, platform.platform(), sys.executable)).encode())
    for filename in sorted(set(CHECKS[key]) | {"tools/verify.py"}):
        path = ROOT / filename
        if path.resolve() != path:
            raise ValueError("检查输入指向其他路径 " + filename)
        digest.update(filename.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    if key == "capture":
        shell = shutil.which("sh")
        if not shell:
            raise ValueError("缺少 sh")
        digest.update(hashlib.sha256(Path(shell).read_bytes()).digest())
    return digest.hexdigest()


def cached(key, run=False):
    path = ROOT / "out" / "verify" / (key + ".json")
    if path.resolve() != path:
        raise ValueError("检查记录路径异常")
    value = signature(key)
    try:
        prior = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        prior = None
    if isinstance(prior, dict) and prior.get("passed") is True and prior.get("fingerprint") == value:
        return "复用"
    if not run:
        return "待验证"
    result = subprocess.run([sys.executable, "-IB", CHECKS[key][0]], cwd=ROOT,
                            stdout=sys.stderr)
    if signature(key) != value:
        raise ValueError("检查中输入变化，未保存结果 " + key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as handle:
        json.dump(dict(check=key, fingerprint=value, passed=result.returncode == 0,
                       inputs=CHECKS[key], head=commit("HEAD")), handle)
    os.replace(handle.name, path)
    return "通过" if result.returncode == 0 else "失败"


def repo_catalog(config, repo, main):
    if repo == "main":
        return main, config["documents"]
    spec = config["repositories"][repo]
    nodes = catalog(dict(schema=config["schema"], components=spec["components"]))
    for key, node in nodes.items():
        targets = node.get("affects", [])
        if (not isinstance(targets, list) or node.get("checks") or
                (targets and node["state"] in {"experiment", "retired"}) or
                any(t not in main or main[t]["state"] == "retired" for t in targets)):
            raise ValueError("跨仓组件关联无效 " + key)
    return nodes, spec["documents"]


def dependents(main, targets):
    """Potential consumers are advisory. They never select checks in a different worktree."""
    related = set(targets)
    while True:
        extra = {k for k, v in main.items() if related.intersection(v.get("needs", []))} - related
        if not extra:
            return sorted(related)
        related.update(extra)


def gitlink(root, rev):
    if rev:
        row = git("ls-tree", rev, "macos/integration", root=root).decode().split()
        if row[:2] == ["160000", "commit"]:
            return row[2]
    else:
        row = git("ls-files", "-s", "macos/integration", root=root).decode().split()
        if len(row) == 4 and row[0] == "160000" and row[2] == "0":
            return row[1]
    raise ValueError("macos/integration 必须是已登记的 Git 子模块")


def external_checks(repo, root, rev, files, read, result):
    if repo == "fox":
        versions = json.loads(read("macos/versions.json"))
        link = gitlink(root, rev)
        if versions["integration"] != link:
            result["issues"].append("橙狐版本清单与 macos/integration 引用不同")
        result["pins"] = {"integration": link, "fki": versions["fki"]}
    elif repo == "kernel":
        result["source_tree"] = git("rev-parse", (rev or result["head"]) + ":source",
                                    root=root).decode().strip()
        prefix = "patches/fixes/"
        series = json.loads(read(prefix + "series.json"))
        listed = [prefix + item["file"] for group in ("common", "fki") for item in series[group]]
        actual = {f for f in files if f.startswith(prefix) and f.endswith(".diff")}
        if len(set(listed)) != len(listed) or actual != set(listed):
            result["issues"].append("可选补丁和 series.json 不一致 " +
                                    " ".join(sorted(actual ^ set(listed))[:5]))


def external_paths(repo, root, rev, delta, files):
    """Check new/changed inputs only. Kernel trees also contain legitimate internal symlinks."""
    issues = []
    if not delta:
        return issues
    if rev:
        rows = git("ls-tree", "-rz", rev, root=root)
    else:
        rows = git("ls-files", "-sz", root=root)
    for row in rows.decode().split("\0"):
        if not row:
            continue
        meta, path = row.split("\t", 1)
        if path not in delta or path not in files:
            continue
        mode = meta.split()[0]
        if mode == "160000" and not (repo == "fox" and path == "macos/integration"):
            issues.append("未登记的子模块 " + path)
        if mode == "120000":
            issues.append("需核对变更的符号链接 " + path)
    for name in sorted(delta & files):
        p = PurePosixPath(name)
        if (not safe_path(name) or {"private", "identity", "inputs"} & set(p.parts)
                or p.suffix.lower() in EXPORT["PRIVATE"] or p.name in {".env", "session.json"}
                or p.name.startswith(".env.")):
            issues.append("需隔离或复核的同步路径 " + name)
        if not rev and (root / name).resolve() != root / name:
            issues.append("拒绝读取符号链接 " + name)
    return issues


def deletion_references(repo, root, base, rev, deleted, files, read, result):
    """Cache only an immutable scan, never a pass/fail or a worktree. Keep all previous hits."""
    if not deleted:
        return []
    if not rev:
        return references(deleted, files, read)
    path = ROOT / "out" / "verify" / ("references-" + repo + ".json")
    key = [str(root), base, rev, hashlib.sha256(Path(__file__).read_bytes()).hexdigest()]
    if path.resolve() == path:
        try:
            prior = json.loads(path.read_bytes())
            if (prior["key"] == key and isinstance(prior["hits"], list) and
                    all(isinstance(s, str) for s in prior["hits"])):
                result["references_reused"] = True
                return prior["hits"]
        except (OSError, ValueError, TypeError, KeyError):
            pass
    # Avoid one git show per script on large trees. Inspect only matching files.
    names = sorted({PurePosixPath(n).name for n in deleted})
    matches = subprocess.run(["git", "--no-optional-locks", "-c", "protocol.allow=never",
                              "grep", "-l", "-z", "-F", "-f", "-", rev, "--",
                              "*.sh", "*.sh.in", "*.py", "*.yml", "*.yaml"],
                             input="\n".join(names).encode(), cwd=root, stdout=subprocess.PIPE)
    if matches.returncode not in (0, 1):
        raise ValueError("未完成删除引用扫描")
    candidates = {s.removeprefix(rev + ":") for s in matches.stdout.decode().split("\0") if s}
    hits = references(deleted, files & candidates, read)
    if path.resolve() == path:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as handle:
                json.dump(dict(key=key, hits=hits), handle)
            os.replace(handle.name, path)
        except OSError:
            pass  # Read-only checkout. The computed result is still valid.
    return hits


def report(args, repo="main"):
    root = ROOT if repo == "main" else getattr(args, repo).resolve()
    branch = identify(repo, root, detached=repo == "main" or args.mode == "release")
    head = commit("HEAD", root)
    rev = revision(args.rev, root, branch, head) if args.rev else None
    base = revision(args.base, root, branch, rev or head)
    config = json.loads(git("show", rev + ":" + CATALOG) if rev and repo == "main"
                        else (ROOT / CATALOG).read_bytes())
    main = catalog(config)
    nodes, documents = repo_catalog(config, repo, main)
    files, read, delta, untracked = snapshot(rev, base, root, None if repo == "main" else [])
    issues = inspect_entries(nodes, files)
    result = dict(mode=args.mode, repo=repo, branch=branch, head=head, base=base, target=rev or "worktree",
                  changes=len(delta), untracked=sorted(untracked), issues=issues,
                  **impact(nodes, delta, documents))
    result["removed_review"] = [f for f in result["review"] if f not in files]
    if repo != "main":
        targets = {t for k in result["direct"] + result["downstream"] for t in nodes[k].get("affects", [])}
        result["main_consumers"] = dependents(main, targets)
        if not issues:
            external_checks(repo, root, rev, files, read, result)
    elif args.mode in ("status", "release"):
        result["legacy_review"] = reviews(config, files, read)
        lock = json.loads(read("manifests/native-rec.json"))
        result["pins"] = {k: lock[k] for k in ("fki", "fki_source", "launcher_sha256")}
    if args.mode == "status":
        result["components"] = nodes
        if repo == "main":
            result["receipts"] = {key: cached(key) for key in CHECKS}
        upstream = git("for-each-ref", "--format=%(upstream)", "refs/heads/" + branch, root=root).decode().strip()
        if re.fullmatch(r"refs/remotes/[^/]+/" + re.escape(branch), upstream):
            ref = git("for-each-ref", "--format=%(objectname)", upstream, root=root).decode().strip()
            result["tracking"] = ref or None
        return result
    if args.mode in ("sync", "release"):
        if repo != "main":
            issues.extend(external_paths(repo, root, rev, delta, files))
        elif rev:
            EXPORT["inventory"](ROOT, rev)
        else:
            issues.extend(inventory_problems(json.loads(read(INPUTS)), files))
            for name in sorted(files):
                if not safe_path(name) or (ROOT / name).is_symlink() or not (ROOT / name).is_file():
                    issues.append("非普通文件 " + name)
        if not rev and git("ls-files", "-u", root=root):
            issues.append("工作区有未合并文件")
        # A source check is not a claim that the runtime matches this version.
        result["references"] = deletion_references(repo, root, base, rev, delta - files, files, read, result)
        if result["references"]:
            issues.append("删除项仍有脚本引用，请复核")
    if args.mode == "affected" and not issues:
        if args.check:
            if not set(args.check) <= set(result["checks"]):
                raise ValueError("所选用例与本次变更无关")
            result["checks"] = sorted(set(args.check))
        result["receipts"] = {key: cached(key, True) for key in result["checks"]}
        if "失败" in result["receipts"].values():
            issues.append("定向检查失败")
    if args.mode == "release":
        if git("status", "--porcelain", "--untracked-files=all"):
            issues.append("主仓未固定为干净提交，未执行三仓核对")
        if not issues:
            for name in ("kernel", "fox"):
                identify(name, getattr(args, name).resolve(), detached=True)
            EXPORT["require_clean"](ROOT)
            EXPORT["inventory"](ROOT, base)
            subprocess.run([sys.executable, "-IB", "tools/gpu-native/launch/verify-rec.py",
                            str(args.fox.resolve()), str(args.kernel.resolve())],
                           cwd=ROOT, check=True, stdout=sys.stderr)
            if commit("HEAD") != base:
                issues.append("三仓核对期间主仓版本改变")
    return result


ERRORS = (KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError)


def run(args):
    if args.repo != "all":
        return report(args, args.repo)
    results, issues = {}, []
    for repo in BRANCHES:
        try:
            item = report(args, repo)
        except ERRORS as exc:
            item = {"repo": repo, "issues": [str(exc)]}
        results[repo] = item
        issues.extend(repo + " " + s for s in item["issues"])
    output = dict(mode=args.mode, repo="all", repositories=results, issues=issues)
    if args.mode == "status" and not issues:
        main, kernel, fox = (results[k] for k in ("main", "kernel", "fox"))
        # A moving development head is expected. Only release enforces the exact combination.
        output["comparison"] = {
            "integration_head_matches_fox": main["head"] == fox["pins"]["integration"],
            "kernel_head_matches_lock": kernel["head"] == main["pins"]["fki"],
            "kernel_source_at_head_matches_lock": kernel["source_tree"] == main["pins"]["fki_source"],
            "kernel_pins_agree": main["pins"]["fki"] == fox["pins"]["fki"],
        }
    return output


def show(r, compact=False):
    if r["repo"] == "all":
        for key, item in r["repositories"].items():
            if "mode" in item:
                show(item, compact=True)
            else:
                print(key, "未检查", *item["issues"])
        if "comparison" in r:
            print("开发提交与配套记录的比较，差异不阻塞日常开发")
            for label, value in zip(("主仓提交", "内核提交", "内核提交内的源码树", "两仓登记的内核版本"),
                                    r["comparison"].values()):
                print(label, "相同" if value else "不同")
        return
    print(r["repo"], r["branch"], "HEAD", r["head"][:12])
    if r["mode"] == "status":
        print("本地上游记录", (r.get("tracking") or "无匹配记录")[:12])
    if r.get("pins"):
        print("配套记录", " ".join(k + "=" + v[:12] for k, v in r["pins"].items()))
    if r.get("source_tree"):
        print("已提交内核源码树", r["source_tree"][:12])
    if r.get("main_consumers"):
        print("主仓可能受影响，按需复核", " ".join(r["main_consumers"]))
    if r.get("references_reused"):
        print("复用同一提交范围的删除引用扫描")
    print(f"{r['mode']}  {r['base'][:10]} → {r['target'][:10]}  变更 {r['changes']} 项")
    if compact and r.get("legacy_review"):
        print("历史引用待复核", sum(len(g["hits"]) for g in r["legacy_review"]), "处，详见主仓 status")
    for item in ([] if compact else r.get("legacy_review", [])):
        print("待复核" if item["hits"] else "引用已变，复核后移除此记录", len(item["hits"]), item["reason"])
        for row in item["hits"]:
            print("  ", row)
    for key, node in ({} if compact else r.get("components", {})).items():
        end = " → " + node["replacement"] if node.get("replacement") else ""
        print(f"{node['state']:10} {key}  {node['label']}{end}")
        if node.get("until"):
            print("  ", node["until"])
    for label, field in (("直接影响", "direct"), ("下游", "downstream"), ("离线用例", "checks")):
        if r[field]:
            print(label, " ".join(r[field]))
    for label, field in (("未跟踪候选", "untracked"), ("待判定", "review"), ("删除引用", "references")):
        names = r.get(field, [])
        if names:
            print(label, len(names), "项", " ".join(names[:5]), "…" if len(names) > 5 else "")
    for key, state in ({} if compact else r.get("receipts", {})).items():
        print("离线检查", key, state)
    if r["review"]:
        removed = len(r["removed_review"])
        print(f"待归类中现存 {len(r['review']) - removed} 项，已删除 {removed} 项。"
              "删除项核对调用方和恢复用途。完整清单加 --json。")
    if r["repo"] == "main" and set(r["direct"] + r["downstream"]) & {"gpu", "kernel", "desktop"}:
        print("核实实际渲染影响。每轮渲染改动仍需完整组合验收。")
    for problem in r["issues"]:
        print("!", problem)
    if r["mode"] == "sync" and r["target"] == "worktree" and r["untracked"]:
        print("候选包含未跟踪文件，不能作为已提交版本的核对结果。")
    if r["mode"] == "release":
        print("仅检查发布前源码与三仓配套。干净重建、实装与实机结果另核。")
    elif r["mode"] == "sync":
        print("仅核对当前仓的入口、路径和删除引用。未发布，未验证运行包。")
    elif r["mode"] == "affected":
        print("仅覆盖列出的离线用例，其余受影响组件仍须按实际改动验证。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["status", "plan", "sync", "affected", "release"])
    parser.add_argument("--repo", choices=[*BRANCHES, "all"], default="main", help="default: main only")
    parser.add_argument("--base", help="compare from this local Git revision, e.g. HEAD~1")
    parser.add_argument("--rev", help="inspect a committed snapshot instead of local files")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--check", choices=sorted(CHECKS), action="append", help="limit affected checks")
    parser.add_argument("--fox", type=Path, default=ROOT.parent/"yudi-orangefox/device-yudi-native")
    parser.add_argument("--kernel", type=Path, default=ROOT.parent/"yudi-gki/kernel-rec")
    args = parser.parse_args()
    if args.check and args.mode != "affected":
        parser.error("--check only applies to affected")
    if args.rev and (args.mode not in ("plan", "sync") or not args.base):
        parser.error("--rev requires plan/sync with --base")
    if args.mode == "release" and args.base:
        parser.error("release checks current HEAD only")
    if args.repo == "all" and (args.mode not in ("status", "plan") or args.base):
        parser.error("all 只用于 status 和工作区 plan。同步和历史范围须指定单仓")
    if args.repo != "main" and args.mode in ("affected", "release"):
        parser.error("affected 仅执行主仓用例，release 由主仓统一核对配套")
    try:
        r = run(args)
    except ERRORS as exc:
        if args.json:
            print(json.dumps({"issues": [str(exc)]}, ensure_ascii=False))
        else:
            print("检查未完成", exc, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        show(r)
    return int(bool(r["issues"]))


if __name__ == "__main__":
    raise SystemExit(main())
