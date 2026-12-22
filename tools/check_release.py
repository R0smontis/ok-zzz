"""发布前检查。只读源码和仓库版本标签，不加载应用。"""
import argparse
import os
import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG = re.compile(r'v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-beta\.([1-9][0-9]*))?')


def release_info(root: Path, tag: str) -> tuple[str, str]:
    match = TAG.fullmatch(tag)
    if not match:
        raise ValueError('标签格式应为 vX.Y.Z 或 vX.Y.Z-beta.N')
    branch = 'develop' if match[4] else 'main'
    project = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    config = (root / 'src/config.py').read_text(encoding='utf-8')
    if project['project']['version'] != tag[1:] or re.findall(r'^version = "([^"]+)"$', config, re.M) != [tag[1:]]:
        raise ValueError(f'pyproject.toml 和 src/config.py 版本应为 {tag[1:]}')
    notes = root / 'docs/releases' / f'{tag}.md'
    header, _, body = notes.read_text(encoding='utf-8').partition('\n')
    summary = header.removeprefix(f'## {tag} ').strip()
    if not header.startswith(f'## {tag} ') or not all(re.search('[一-鿿]', part) for part in (summary, body)):
        raise ValueError(f'{notes} 首行应为 ## {tag} 中文摘要，并包含中文正文')
    return branch, f'{tag} — {summary}'


def check_order(tag: str, published: list[str]) -> None:
    candidate = TAG.fullmatch(tag)
    version = tuple(map(int, candidate.groups()[:3]))
    for previous in published:
        old = TAG.fullmatch(previous)
        if not old:
            continue
        base = tuple(map(int, old.groups()[:3]))
        # 正式版可在更高版本的 beta 测试期间发布热修复。
        if not old[4] and base >= version:
            raise ValueError(f'{tag} 未超过正式版 {previous}')
        if old[4] and candidate[4] and (base, int(old[4])) >= (version, int(candidate[4])):
            raise ValueError(f'{tag} 未超过测试版 {previous}')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tag')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--publish', action='store_true', help='检查远端分支与版本顺序')
    mode.add_argument('--tagged', action='store_true', help='确认远端标签与待发布提交一致')
    args = parser.parse_args()
    branch, title = release_info(ROOT, args.tag)
    if args.publish or args.tagged:
        def git(*cmd: str) -> str:
            return subprocess.check_output(['git', *cmd], cwd=ROOT, text=True).strip()

        refs = git('ls-remote', 'origin', 'refs/heads/' + branch, 'refs/tags/v*')
        remote = {name: sha for sha, name in (line.split() for line in refs.splitlines())}
        sha = git('rev-parse', 'HEAD')
        if sha != remote.get('refs/heads/' + branch):
            raise ValueError(f'{args.tag} 必须指向 origin/{branch} 最新提交')
        ref = 'refs/tags/' + args.tag
        published = [name.removeprefix('refs/tags/') for name in remote if name.startswith('refs/tags/')]
        if args.tagged:
            if remote.get(ref + '^{}', remote.get(ref)) != sha:
                raise ValueError(f'远端标签 {args.tag} 与待发布提交不符')
            published.remove(args.tag)
        check_order(args.tag, published)
        if 'GITHUB_OUTPUT' in os.environ:
            with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as output:
                print(f'title={title}', file=output)
                print(f'stable={str(branch == "main").lower()}', file=output)
    print(f'{branch} / {title}')


if __name__ == '__main__':
    main()
