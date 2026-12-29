"""检查仓库 Markdown 的相对链接、大小写与锚点。

用法：python scripts/check_docs_links.py [--list]

- 链接目标必须存在于 Git 索引中（大小写精确匹配），目录链接需至少包含一个文件。
- 带 #锚点 的链接检查目标文件中是否存在对应标题锚点。
- 外部链接（http/https/mailto 等）不检查；代码块和行内代码中的示例不检查。
"""

import argparse
import re
import subprocess
import sys
import unicodedata
import urllib.parse
from pathlib import Path

LINK = re.compile(r"!?\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
EXTERNAL = re.compile(r"^(https?|mailto|tel|data|javascript):", re.IGNORECASE)


def git_files(root: Path) -> set[str]:
    result = subprocess.run(
        ["git", "-c", "core.quotepath=false", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=root, check=True, capture_output=True)
    return set(result.stdout.decode("utf-8").splitlines())


def slugify(text: str) -> str:
    text = re.sub(r"[`*_~]", "", text.strip().lower())
    kept = []
    for char in text:
        category = unicodedata.category(char)
        if char.isalnum() or char in " -" or category.startswith(("L", "N")):
            kept.append(char)
    slug = re.sub(r"-+", "-", "".join(kept).strip().replace(" ", "-"))
    return slug


def anchors(text: str) -> set[str]:
    found: set[str] = set()
    counts: dict[str, int] = {}
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = re.match(r"^#{1,6}\s+(.*)$", line)
        if match:
            base = slugify(match.group(1))
            index = counts.get(base, 0)
            counts[base] = index + 1
            found.add(base if index == 0 else f"{base}-{index}")
    for anchor in re.findall(r'(?:id|name)="([^"]+)"', text):
        found.add(anchor.lower())
    return found


def strip_code(text: str) -> str:
    lines, in_fence = [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            lines.append("")
            continue
        lines.append("" if in_fence else re.sub(r"`[^`]*`", "", line))
    return "\n".join(lines)


def resolve(md: str, raw: str) -> tuple[str, str, bool]:
    raw = raw.strip("<>")
    path_part, _, anchor = raw.partition("#")
    decoded = urllib.parse.unquote(path_part)
    if decoded.startswith("/"):
        target = decoded.lstrip("/")
    else:
        target = Path(md).parent.joinpath(decoded).as_posix()
        target = _normalize(target)
    is_dir = decoded.endswith("/")
    return target, urllib.parse.unquote(anchor), is_dir


def _normalize(path: str) -> str:
    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def check(root: Path) -> tuple[list[str], int]:
    files = git_files(root)
    markdown = sorted(f for f in files if f.endswith(".md"))
    errors: list[str] = []
    link_count = 0
    cache: dict[str, set[str]] = {}
    for md in markdown:
        text = (root / md).read_text(encoding="utf-8", errors="replace")
        cleaned = strip_code(text)
        for line_no, line in enumerate(cleaned.splitlines(), 1):
            for match in LINK.finditer(line):
                raw = match.group(1)
                if EXTERNAL.match(raw) or raw.startswith("#") or not raw:
                    continue
                link_count += 1
                target, anchor, is_dir = resolve(md, raw)
                if target and target not in files:
                    exists = any(f.startswith(target + "/") for f in files) if target else False
                    if not exists:
                        errors.append(f"{md}:{line_no}: 目标不存在或大小写不符: {raw}")
                        continue
                    is_dir = True
                if anchor and not is_dir and target.endswith(".md"):
                    if target not in cache:
                        cache[target] = anchors((root / target).read_text(encoding="utf-8", errors="replace"))
                    if anchor.lower() not in cache[target]:
                        errors.append(f"{md}:{line_no}: 锚点不存在: {raw}")
    return errors, link_count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="列出当前 Markdown 文件清单")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    if args.list:
        for path in sorted(git_files(root)):
            if path.endswith(".md"):
                print(path)
        return 0
    errors, link_count = check(root)
    if errors:
        print(f"文档链接检查失败：{len(errors)} 处问题")
        for error in errors:
            print("  " + error)
        return 1
    print(f"文档链接检查通过（{link_count} 个相对链接）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
