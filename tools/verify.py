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


def git(*args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=ROOT)


def commit(name):
    return git("rev-parse", "--verify", "--end-of-options", name + "^{commit}").decode().strip()


def paths(*args):
    return set(filter(None, git(*args).decode().split("\0")))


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
    all_nodes = direct.copy()
    while True:
        more = {k for k, v in nodes.items() if all_nodes.intersection(v.get("needs", []))} - all_nodes
        if not more:
            break
        all_nodes.update(more)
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
    pattern = re.compile(r"(?<![\w./-])(?:tools|source|tests|manifests|vendor|docs)/[\w./+-]+")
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


def snapshot(rev, base):
    # No checkout, stash, staging or working tree cleanup. A commit uses only its Git blobs.
    if rev:
        files = paths("ls-tree", "-r", "-z", "--name-only", rev)
        def read(name):
            return git("show", rev + ":" + name).decode("utf-8", "replace")
        untracked = set()
    else:
        def read(name):
            f = ROOT / name
            if not safe_path(name) or f.resolve() != f:
                raise ValueError("拒绝读取符号链接 " + name)
            return f.read_text(encoding="utf-8", errors="replace")
        managed = [".github", "docs", "manifests", "source", "tests", "tools", "vendor"]
        untracked = paths("ls-files", "-z", "--others", "--exclude-standard", "--", *managed)
        tracked = paths("ls-files", "-z", "--cached")
        files = (tracked - paths("ls-files", "-z", "--deleted")) | untracked
    delta = paths("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base,
                  *([rev] if rev else []), "--") | untracked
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


def report(args):
    rev = commit(args.rev) if args.rev else None
    base = commit(args.base) if args.base else rev or commit("HEAD")
    files, read, delta, untracked = snapshot(rev, base)
    config = json.loads(read(CATALOG))
    nodes = catalog(config)
    issues = inspect_entries(nodes, files)
    result = dict(mode=args.mode, base=base, target=rev or "worktree",
                  changes=len(delta), untracked=sorted(untracked), issues=issues,
                  **impact(nodes, delta, config["documents"]))
    if args.mode in ("status", "release"):
        result["legacy_review"] = reviews(config, files, read)
    if args.mode == "status":
        result["components"] = nodes
        result["receipts"] = {key: cached(key) for key in CHECKS}
        return result
    if args.mode in ("sync", "release"):
        if rev:
            EXPORT["inventory"](ROOT, rev)
        else:
            issues.extend(inventory_problems(json.loads(read(INPUTS)), files))
            if git("ls-files", "-u"):
                issues.append("工作区有未合并文件")
            for name in sorted(files):
                if not safe_path(name) or (ROOT / name).is_symlink() or not (ROOT / name).is_file():
                    issues.append("非普通文件 " + name)
        # A source check is not a claim that the runtime matches this version.
        result["references"] = references(delta - files, files, read)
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
            EXPORT["require_clean"](ROOT)
            EXPORT["inventory"](ROOT, base)
            subprocess.run([sys.executable, "-IB", "tools/gpu-native/launch/verify-rec.py",
                            str(args.fox.resolve()), str(args.kernel.resolve())],
                           cwd=ROOT, check=True, stdout=sys.stderr)
            if commit("HEAD") != base:
                issues.append("三仓核对期间主仓版本改变")
    return result


def show(r):
    print(f"{r['mode']}  {r['base'][:10]} → {r['target'][:10]}  变更 {r['changes']} 项")
    for item in r.get("legacy_review", []):
        print("待复核" if item["hits"] else "引用已变，复核后移除此记录", len(item["hits"]), item["reason"])
        for row in item["hits"]:
            print("  ", row)
    for key, node in r.get("components", {}).items():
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
    for key, state in r.get("receipts", {}).items():
        print("离线检查", key, state)
    if r["review"]:
        print("未分类路径按需复核，不能据此跳过相关验证。完整清单加 --json。")
    if set(r["direct"] + r["downstream"]) & {"gpu", "kernel", "desktop"}:
        print("核实实际渲染影响。每轮渲染改动仍需完整组合验收。")
    for problem in r["issues"]:
        print("!", problem)
    if r["mode"] == "sync" and r["target"] == "worktree" and r["untracked"]:
        print("候选包含未跟踪文件，不能作为已提交版本的核对结果。")
    if r["mode"] == "release":
        print("仅检查发布前源码与三仓配套。干净重建、实装与实机结果另核。")
    elif r["mode"] == "sync":
        print("仅检查源码路径、清单与删除引用。未发布，未验证运行包。")
    elif r["mode"] == "affected":
        print("仅覆盖列出的离线用例，其余受影响组件仍须按实际改动验证。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["status", "plan", "sync", "affected", "release"])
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
    try:
        r = report(args)
    except (KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as exc:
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
