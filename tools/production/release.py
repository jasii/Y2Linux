#!/usr/bin/env python3
"""One command per release step: bump the identity, build and seal, publish.

    release.py bump --version 1.0.0-beta.3
    release.py build --label 52            # resumes out/build; --clean starts over
    release.py publish --label 52 --title "Y2Linux 1.0 Beta 3" --notes notes.md --yes
    release.py prune --dry-run
    release.py github-prune --dry-run      # keep the 10 newest GitHub releases (publish does this itself)
    release.py sync-contract               # copy y2p-contract into Y2Reborn (then commit Y2Reborn)

`build` never touches GitHub or a device. It resumes the one build workspace
out/build at the kernel (a missing workspace, or --clean, builds from
scratch), runs the release checks in parallel lanes, signs the over-the-air
update, scans every image for MediaTek firmware and assembles everything a
release needs under out/release-<label>/; afterwards only the two newest
release outputs stay (prune). Build folders are never copied: a copy keeps
absolute paths, symlinks and library search paths of its origin (Beta 2's
build still used libraries of build 34). `build` also refuses to start while
Y2Reborn's copy of the shared contract crate differs from Y2Linux's
(platform/crates/y2p-contract; `sync-contract` copies it). `publish` tags and pushes
both repositories and creates the GitHub release with every file it needs,
the source archives included, then keeps only the newest GitHub releases
(github-prune). Until 9.3.42 a release linked source archives of the release
that first carried them (baseline-120 held the kernel and toolchain sources of
every later one); github-prune moves such an archive to a kept release before
the release that carries it goes.
"""
import argparse
import concurrent.futures
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
REBORN = PROJECT.parent / 'Y2Reborn'
OUT = PROJECT / 'out'
REPO = 'jasii/Y2Linux'
KEY = Path.home() / '.local/share/y2linux/signing/jasii-release-20261208.key'
KEY_ID = 'jasii-release-20261208'
STOCK = Path(os.environ.get('Y2_STOCK_PACKAGE', '/home/luca/Dokumente/Code/Y2Player/y2_v3.2.0_FM-20260813'))
WORKSPACE = OUT / 'build'
# The platform/Reborn contract types (docs/planning/PLATFORM-RUST-PORT-PLAN.md §4): Y2Linux holds the crate,
# Y2Reborn a copy with a stamp naming the Y2Linux commit and the tree hash it was made from.
CONTRACT = Path('platform/crates/y2p-contract')
CONTRACT_COPY = Path('crates/y2p-contract')
CONTRACT_STAMP = 'Y2LINUX-SOURCE'


def git(repo, *args):
    return subprocess.check_output(['git', *args], cwd=repo, text=True).strip()


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def contract_tree(directory):
    """SHA-256 over the crate's files (path and content, sorted), without the stamp and build output."""
    digest = hashlib.sha256()
    for path in sorted(p for p in directory.rglob('*') if p.is_file()):
        relative = path.relative_to(directory)
        if relative.parts[0] == 'target' or relative == Path(CONTRACT_STAMP):
            continue
        digest.update(str(relative).encode() + b'\0' + sha256(path).encode() + b'\n')
    return digest.hexdigest()


def contract_difference():
    """Why Y2Reborn's y2p-contract is not Y2Linux's, or None when they are the same files."""
    source, copy = PROJECT / CONTRACT, REBORN / CONTRACT_COPY
    if not copy.is_dir():
        return f'Y2Reborn has no {CONTRACT_COPY}'
    if contract_tree(source) != contract_tree(copy):
        return f'Y2Reborn {CONTRACT_COPY} differs from Y2Linux {CONTRACT}'
    return None


def sync_contract(args=None):
    source, copy = PROJECT / CONTRACT, REBORN / CONTRACT_COPY
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns('target'))
    (copy / CONTRACT_STAMP).write_text(
        f'# Copy of Y2Linux {CONTRACT} made by tools/production/release.py sync-contract; edit it there.\n'
        f'y2linux_commit {git(PROJECT, "rev-parse", "HEAD")}\n'
        f'tree_sha256 {contract_tree(source)}\n')
    print(f'{copy}: copied; commit Y2Reborn')


class Steps:
    """Run named steps, log each to <folder>/<name>.log and record durations."""

    def __init__(self, logs):
        self.logs = logs
        self.durations = {}

    def run(self, name, argv, env=None, log=None):
        started = time.monotonic()
        with open(self.logs / (log or name + '.log'), 'a') as stream:
            result = subprocess.run([str(a) for a in argv], cwd=PROJECT, env=env, stdout=stream,
                                    stderr=subprocess.STDOUT)
        self.durations[name] = round(time.monotonic() - started, 1)
        if result.returncode:
            raise SystemExit(f'{name} failed ({result.returncode}); see {self.logs / (log or name + ".log")}')


# ---------------------------------------------------------------- bump

def bump(args):
    release = PROJECT / 'tools/production/release.json'
    identity = json.loads(release.read_text())
    old = identity['release_version']
    if not re.fullmatch(r'\d+\.\d+\.\d+(-[a-z]+\.\d+(\.\d+)*)?', args.version):
        raise SystemExit('version must look like 1.0.0, 1.0.0-beta.3, 1.0.0-beta.4.1 or 1.0.0-beta.9.2.1')
    prefix, minor = identity['rootfs_version'].rsplit('.', 1)
    identity.update(release_version=args.version,
                    rootfs_version=f'{prefix}.{int(minor) + 1}',
                    build_id='Y2LINUX-' + re.sub(r'-([A-Z]+)\.(\d+(\.\d+)*)$', r'-\1-\2', args.version.upper()),  # Y2LINUX-1.0.0-BETA-3, -BETA-4.1, -BETA-9.2.1
                    update_sequence=args.sequence or identity['update_sequence'] + 100)
    release.write_text(json.dumps(identity, indent=2) + '\n')
    config = PROJECT / 'kernel/config/production.config'
    text = config.read_text()
    text, count = re.subn(r'^CONFIG_LOCALVERSION="-y2linux-[^"]+"$', f'CONFIG_LOCALVERSION="-y2linux-{args.version}"',
                          text, flags=re.M)
    assert count == 1, 'CONFIG_LOCALVERSION'
    config.write_text(text)
    receipts = PROJECT / 'tests/test_reborn_receipts.py'
    text = receipts.read_text()
    assert text.count(f"'{old}',") == 1, 'test_reborn_receipts expectation'
    receipts.write_text(text.replace(f"'{old}',", f"'{args.version}',"))
    cargo = REBORN / 'Cargo.toml'
    text = cargo.read_text()
    text, count = re.subn(r'^version = "[^"]+"$', f'version = "{args.version}"', text, count=1, flags=re.M)
    assert count == 1, 'Reborn Cargo.toml version'
    cargo.write_text(text)
    # Reborn's platform contract test records the release version it reads from this repository.
    recorded = REBORN / 'crates/reborn-platform/tests/platform-contract.expected.json'
    text = recorded.read_text()
    assert f'value: \\"{old}-' in text, 'Reborn platform contract fixture'
    recorded.write_text(text.replace(f'value: \\"{old}-', f'value: \\"{args.version}-'))
    subprocess.run(['cargo', 'update', '--workspace', '--offline'], cwd=REBORN, check=True)
    # The version is in every workspace crate's build hash: the old version's host build output would stay
    # forever (Y2Reborn's target/debug reached 197 GB over 132 versions, 2026-11-28).
    subprocess.run(['cargo', 'clean', '--offline', '--profile', 'dev'], cwd=REBORN, check=True)
    print(f'{old} -> {args.version}, sequence {identity["update_sequence"]}, root {identity["rootfs_version"]}.\n'
          'Review, run the checks, commit both repositories, then: release.py build --label <N>')


# ---------------------------------------------------------------- build

def stock_radio_files(stock_system):
    """The reviewed radio files of the stock system.img, read by the platform's own reader: a host build
    of y2-platform runs `firmware install` on a scratch root (no process starts below a fixture root)."""
    subprocess.run(['cargo', 'build', '--offline', '--locked', '-q', '-p', 'y2-platform'],
                   cwd=PROJECT / 'platform', check=True)
    binary = PROJECT / 'platform/target/debug/y2-platform'
    with tempfile.TemporaryDirectory(prefix='y2-radiofw-') as root:
        subprocess.run([str(binary), 'firmware', 'install', str(stock_system)], check=True,
                       stdout=subprocess.DEVNULL, env={'PATH': '/usr/bin:/bin', 'Y2_ROOT': root})
        installed = Path(root, 'data/firmware/mt6582')
        return {path.name: path.read_bytes() for path in sorted(installed.iterdir()) if path.is_file()}


def firmware_free(images, stock_system):
    files = stock_radio_files(stock_system)
    probes = [data[4096:4160] for data in files.values() if len(data) > 8192]
    if not probes:
        raise SystemExit('firmware scan: no probes from the stock system.img')
    result = {}
    for image in images:
        data = image.read_bytes()
        blobs = [data]
        for match in re.finditer(b'\x1f\x8b\x08', data[:64 << 20]):
            try:
                blobs.append(gzip.GzipFile(fileobj=io.BytesIO(data[match.start():])).read())
            except Exception:
                pass
        result[image.name] = any(probe in blob for blob in blobs for probe in probes)
    return result


def deterministic_tar(output, root, members, epoch):
    def normalise(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ''
        info.mtime = epoch
        return info
    with tarfile.open(output, 'w', format=tarfile.PAX_FORMAT) as archive:
        for member in sorted(members):
            for path in sorted([root / member, *(root / member).rglob('*')] if (root / member).is_dir() else [root / member]):
                archive.add(path, arcname=path.relative_to(root.parent).as_posix(), recursive=False, filter=normalise)


def build(args):
    for repo in (PROJECT, REBORN):
        if git(repo, 'status', '--porcelain'):
            raise SystemExit(f'{repo.name}: commit the reviewed source first')
    difference = contract_difference()
    if difference:
        raise SystemExit(f'{difference}: run release.py sync-contract and commit Y2Reborn')
    folder = WORKSPACE
    release = OUT / f'release-{args.label}'
    if (release / 'summary.json').exists():
        raise SystemExit(f'{release.name} is a finished release output; pick another label')
    shutil.rmtree(release, ignore_errors=True)  # a failed attempt
    release.mkdir(parents=True)
    logs = release / 'receipts'
    logs.mkdir()
    steps = Steps(logs)
    started = time.monotonic()

    fresh = args.clean or not (folder / 'buildroot/.config').exists()
    if fresh:
        shutil.rmtree(folder, ignore_errors=True)
    else:
        # Outputs of the previous run must not pass for this one's.
        for stale in [*folder.glob('*.log'), folder / 'release-inventory.json', *folder.glob('data-seed-*')]:
            stale.unlink(missing_ok=True) if stale.is_file() else shutil.rmtree(stale, ignore_errors=True)
        shutil.rmtree(folder / 'buildroot/legal-info', ignore_errors=True)
    command = ['python3', 'tools/production/build.py', '--output', folder.relative_to(PROJECT), '--public']
    if not fresh:
        command += ['--resume', 'kernel']
    steps.run('build', command, log='build.log')
    versions = json.loads((folder / 'versions.json').read_text())
    version = versions['release_version']
    base = args.base_package.resolve() if args.base_package else previous_package(release)

    update, first = release / 'update', release / 'first-install'
    builder = ['python3', 'tools/build/run.py', '--output', folder.relative_to(PROJECT), '--']
    legal_env = dict(os.environ, PATH=str(PROJECT / '.cache/host-tools') + os.pathsep + os.environ['PATH'],
                     BR2_DL_DIR=str(PROJECT / '.cache/buildroot-dl'), Y2_ARTIFACT_DIR=str(folder), LC_ALL='C', TZ='UTC')
    moment = time.monotonic()

    def legal(name, argv, log=None):
        steps.run(name, argv, env=legal_env, log=log)
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        lanes = [
            [('production-tests', builder + ['sh', '/project/tools/production/tests.sh'])],
            [('package', ['python3', 'tools/production/system_update.py', '--build', folder, '--base', base,
                          '--fallback-rootfs', base / 'Y2ROOT.img', '--output', update, '--public']),
             ('package-validation', ['python3', 'tools/production/validate.py', update, '--build', folder]),
             ('package-privacy', ['sh', '-c', f'python3 tools/production/privacy.py --tree "{update}" && '
                                  f'python3 tools/production/privacy.py --root-image "{update}/Y2ROOT.img"'])],
            [('elf-closure', ['python3', 'tools/production/check_elf.py', folder / 'buildroot/target']),
             ('installed-arm', ['python3', 'tools/production/check_installed_arm.py', '--build', folder])],
            [('release-inventory', ['python3', 'tools/production/release_inventory.py', '--build', folder,
                                    '--output', folder / 'release-inventory.json'])],
            [('first-install-package', ['python3', 'tools/production/package.py', '--build', folder, '--output', first,
                                        '--stock', STOCK, '--public']),
             ('first-install-validation', ['python3', 'tools/production/validate.py', first, '--build', folder])],
        ]
        futures = [pool.submit(lambda lane=lane: [steps.run(*step) for step in lane]) for lane in lanes]
        # Buildroot's make must not run twice on one output folder at a time.
        futures[3] = pool.submit(lambda inventory=futures[3]: (inventory.result(), legal(
            'legal-info', ['make', '-C', PROJECT / '.cache/sources/buildroot-2026.08', f'O={folder / "buildroot"}',
                           f'BR2_EXTERNAL={PROJECT / "buildroot"}', 'legal-info'])))
        for future in futures:
            future.result()
    steps.durations['checks (parallel)'] = round(time.monotonic() - moment, 1)
    suite = (logs / 'production-tests.log').read_text()
    ran = sum(int(n) for n in re.findall(r'^Ran (\d+) tests?', suite, re.M))
    if re.search(r'^(FAIL|ERROR):', suite, re.M):
        raise SystemExit('production tests reported failures')

    ota = release / 'ota'
    steps.run('ota-sign', ['python3', 'tools/update/package.py', 'candidate', update, '--output', ota,
                           '--private', args.key, '--key-id', KEY_ID, '--rollback-allowed', '--notes', args.notes],
              log='ota-release.json')
    moment = time.monotonic()
    images = [first / name for name in ('Y2ROOT.img', 'BOOTIMG.img', 'RECOVERY.img', 'Y2DATA.img')]
    scan = firmware_free(images, STOCK / 'system.img')
    steps.durations['firmware-scan'] = round(time.monotonic() - moment, 1)
    if any(scan.values()):
        raise SystemExit(f'MediaTek firmware found in {[name for name, hit in scan.items() if hit]}')

    moment = time.monotonic()
    assets = release / 'assets'
    assets.mkdir()
    for path in ota.iterdir():
        shutil.copy2(path, assets / path.name)
    name = f'Y2Linux-{version}-first-install'
    staging = release / name
    shutil.copytree(first, staging)
    # The images barely compress; -6 instead of -9 costs ~1 % size.
    subprocess.run(['zip', '-q', '-r', '-6', assets / f'{name}.zip', name], cwd=release, check=True)
    shutil.rmtree(staging)
    legal_info = folder / 'buildroot/legal-info'
    epoch = int(json.loads((PROJECT / 'buildroot/inputs.lock.json').read_text())['source_date_epoch'])
    own = sorted(path.name for path in (legal_info / 'sources').iterdir()
                 if path.name.startswith(('y2-', 'reborn')))
    third = release / 'third-party.tar'
    deterministic_tar(third, legal_info, [f'sources/{path.name}' for path in (legal_info / 'sources').iterdir()
                                          if path.name not in own] + ['host-sources'], epoch)
    third_name = f'Y2Linux-sources-third-party-{sha256(third)[:12]}.tar'
    third.rename(assets / third_name)
    note = legal_info / 'THIRD-PARTY-SOURCES.txt'
    note.write_text(f'The package sources listed in manifest.csv and host-manifest.csv, except this project\'s own '
                    f'packages (sources/{", sources/".join(own)}), are in {third_name} '
                    f'(SHA-256 {sha256(assets / third_name)}), attached to this release.\n')
    # glibc and GCC's runtime libraries come from the prebuilt Bootlin toolchain,
    # whose sources legal-info does not save (V1 readiness A7).
    sys.path.insert(0, str(PROJECT))  # run as a script: tools/ is not on the path
    from tools.production.toolchain_sources import archive as toolchain_sources
    toolchain = toolchain_sources()
    shutil.copy2(toolchain, assets / toolchain.name)
    with note.open('a') as stream:
        stream.write(f'glibc and the GCC runtime libraries come from the prebuilt Bootlin toolchain; their sources '
                     f'are in {toolchain.name} (SHA-256 {sha256(toolchain)}), attached to this release.\n')
    deterministic_tar(assets / f'Y2Linux-{version}-sources-buildroot-legal-info.tar', legal_info,
                      [path.name for path in legal_info.iterdir() if path.name not in ('sources', 'host-sources')]
                      + [f'sources/{name}' for name in own], epoch)
    # The exact kernel release the images carry, e.g. linux-6.18.56.tar.xz.
    linux = PROJECT / '.cache/downloads' / f"linux-{versions['kernel_version'].split('-', 1)[0]}.tar.xz"
    shutil.copy2(linux, assets / linux.name)
    sums = ''.join(f'{sha256(path)}  {path.name}\n' for path in sorted(assets.iterdir()) if path.name != 'SHA256SUMS')
    (assets / 'SHA256SUMS').write_text(sums)
    steps.durations['assets'] = round(time.monotonic() - moment, 1)
    steps.durations['total'] = round(time.monotonic() - started, 1)

    summary = {'label': args.label, 'release_version': version, 'kernel_version': versions['kernel_version'],
               'update_sequence': versions['update_sequence'], 'linux_commit': versions['build_git_commit'],
               'reborn_commit': versions['reborn_source_commit'], 'build': str(folder.relative_to(PROJECT)),
               'clean_build': fresh,
               'base_package': str(base), 'production_tests': ran, 'firmware_found': scan,
               'images': {path.name: sha256(path) for path in images},
               'assets': {path.name: path.stat().st_size for path in sorted(assets.iterdir())},
               'durations_s': steps.durations}
    (release / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    # Small receipts outlive the pruned build (archive convention since 13).
    receipts = OUT / f'deep-sleep-final/build{args.label}-receipts'
    shutil.copytree(logs, receipts, dirs_exist_ok=True)
    shutil.copy2(release / 'summary.json', receipts / 'summary.json')
    print(json.dumps(summary, indent=2))
    if not args.no_prune:
        prune(args.keep)


def previous_package(current=None):
    """The sealed update package of the newest published release: what players run."""
    finished = sorted((path for path in OUT.glob('release-*') if path != current and
                       (path / 'published.json').exists() and (path / 'update/manifest.json').exists()),
                      key=lambda path: path.stat().st_mtime, reverse=True)
    legacy = sorted((path for path in OUT.glob('y2linux-*-update') if (path / 'manifest.json').exists()),
                    key=lambda path: path.stat().st_mtime, reverse=True)
    for candidate in [path / 'update' for path in finished] + legacy:
        return candidate
    raise SystemExit('pass --base-package: the sealed update package of the previous release')


# ---------------------------------------------------------------- prune

def prune(keep=2, dry_run=False):
    """Keep the build workspace and the `keep` newest release outputs in out/.

    Older build folders are out/power-final-*-build; release outputs are
    out/release-* and the older names (y2linux-*, release-NN-assets, candidate
    packages). Archives (deep-sleep-final), REA work and screenshots are never
    touched. A build that a kept build still references by absolute path is
    not deleted.
    """
    def newest(paths):
        return sorted(paths, key=lambda path: path.stat().st_mtime, reverse=True)
    older = newest(path for path in OUT.glob('power-final-*-build') if path.is_dir())
    # Before the first workspace build, the newest older build is the one kept.
    builds = ([WORKSPACE] if WORKSPACE.is_dir() else []) + older
    releases = newest(path for path in OUT.glob('release-*') if path.is_dir() and
                      (path / 'summary.json').exists())
    legacy = [path for pattern in ('y2linux-*', 'release-*-assets', 'release-*')
              for path in OUT.glob(pattern) if path.is_dir() and not (path / 'summary.json').exists()]
    # The workspace is the only build; older per-release build folders go.
    kept, doomed = builds[:1], builds[1:]
    kept_releases = releases[:keep]
    try:
        # The next release's base: the newest published one, never pruned.
        base = previous_package()
        base = base.parent if base.name == 'update' else base
        if base not in kept_releases:
            kept_releases = kept_releases[:keep - 1] + [base]
    except SystemExit:
        pass
    doomed += [path for path in releases[keep:] + legacy if path not in kept_releases]
    # One pass per kept build: which other build folders does it still name?
    # Plain Python: no dependency on the host grep (the locked one lacks -I/-o).
    pattern = re.compile(re.escape(os.fsencode(OUT)) + rb'/([A-Za-z0-9._-]+-build)/')
    needle = os.fsencode(OUT) + b'/'
    referenced = {}
    for build in kept:
        names = set()
        for directory, folders, files in os.walk(build):
            folders[:] = [name for name in folders if name != '.git']
            for name in files:
                path = Path(directory) / name
                try:
                    if path.is_symlink():
                        data = os.fsencode(os.readlink(path)) + b'/'
                    else:
                        data = path.read_bytes()
                except OSError:
                    continue
                if needle in data:
                    names.update(match.decode() for match in pattern.findall(data))
        for name in names:
            referenced.setdefault(name, []).append(build.name)
    removed, skipped = [], []
    for path in sorted(set(doomed)):
        if path in builds:
            users = [user for user in referenced.get(path.name, []) if user != path.name]
            if users:
                skipped.append(f'{path.name} (still referenced by {", ".join(users)})')
                continue
        removed.append(path.name)
        if not dry_run:
            shutil.rmtree(path)
    # Reborn changes version every release and Buildroot builds it in a new
    # folder each time (~325 MB): keep only the current version's.
    # (Without the Reborn checkout, as in the build container, nothing goes.)
    try:
        version = re.search(r'^version = "([^"]+)"$', (REBORN / 'Cargo.toml').read_text(), re.M).group(1)
    except (OSError, AttributeError):
        version = None
    for path in sorted((WORKSPACE / 'buildroot/build').glob('reborn-*')) if version else []:
        if path.is_dir() and path.name != f'reborn-{version}':
            removed.append(f'{WORKSPACE.name}/buildroot/build/{path.name}')
            if not dry_run:
                shutil.rmtree(path)
    # y2-platform's version is the git tree of platform/ (y2-platform.mk): keep only the current one.
    try:
        tree = git(PROJECT, 'rev-parse', '--short=12', 'HEAD:platform')
    except (OSError, subprocess.CalledProcessError):
        tree = None
    for path in sorted((WORKSPACE / 'buildroot/build').glob('y2-platform-*')) if tree else []:
        if path.is_dir() and path.name != f'y2-platform-{tree}':
            removed.append(f'{WORKSPACE.name}/buildroot/build/{path.name}')
            if not dry_run:
                shutil.rmtree(path)
    # Locked build environments: only the base and the one of the current lock.
    lock = hashlib.sha256((PROJECT / 'tools/build/inputs.lock.json').read_bytes() +
                          (PROJECT / 'tools/build/connectivity-host.lock.json').read_bytes()).hexdigest()
    for path in sorted((PROJECT / '.cache').glob('environment-*')):
        if path.is_dir() and path.name != 'environment-m5-' + lock[:12]:
            removed.append('.cache/' + path.name)
            if not dry_run:
                shutil.rmtree(path)
    print(('would remove: ' if dry_run else 'removed: ') + (', '.join(removed) or 'nothing'))
    if skipped:
        print('kept, still in use: ' + '; '.join(skipped))
    return removed, skipped


# ---------------------------------------------------------------- publish

GITHUB_KEEP = 10
DOWNLOAD = re.compile(rf'/{re.escape(REPO)}/releases/download/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)')


def gh(*args):
    subprocess.run(['gh', *map(str, args)], check=True)


def github_releases():
    """Every published (non-draft) GitHub release, newest first."""
    pages = subprocess.check_output(['gh', 'api', '--paginate', f'repos/{REPO}/releases', '--jq', '.[]|@json'],
                                    text=True)
    releases = [release for release in map(json.loads, pages.splitlines()) if not release['draft']]
    return sorted(releases, key=lambda release: release['published_at'], reverse=True)


def prune_github(keep=GITHUB_KEEP, dry_run=False):
    """Keep the `keep` newest GitHub releases; delete the older ones (their git tags stay).

    A kept release of 9.3.42 or earlier may link a source archive that an older
    release carries. Before that release goes, the archive is copied to the
    newest kept release that links it and the text of every kept release is
    pointed there: no kept release loses its sources.
    """
    releases = github_releases()
    kept, doomed = releases[:keep], releases[keep:]
    doomed_tags = {release['tag_name'] for release in doomed}
    moves = {}  # (tag that carries it, asset) -> kept tag it moves to; newest linking release first
    for release in kept:
        for tag, name in DOWNLOAD.findall(release['body'] or ''):
            if tag in doomed_tags:
                moves.setdefault((tag, name), release['tag_name'])
    carried = {release['tag_name']: {asset['name'] for asset in release['assets']} for release in kept}
    for (old, name), new in sorted(moves.items()):
        print(f'{"would move" if dry_run else "moving"} {name}: {old} -> {new}')
        if dry_run or name in carried[new]:
            continue
        with tempfile.TemporaryDirectory(prefix='y2-release-asset-') as folder:
            gh('release', 'download', old, '-R', REPO, '-p', name, '-D', folder)
            gh('release', 'upload', new, '-R', REPO, Path(folder) / name)
    for release in kept:
        body = release['body'] or ''
        text = body
        for (old, name), new in moves.items():
            text = text.replace(f'/download/{old}/{name}) (attached to `{old}`)',
                                f'/download/{new}/{name}) (attached to `{new}`)')
            text = text.replace(f'/download/{old}/{name}', f'/download/{new}/{name}')
        if text != body:
            print(f'{"would point" if dry_run else "pointing"} {release["tag_name"]} at the moved sources')
            if not dry_run:
                with tempfile.NamedTemporaryFile('w', suffix='.md', prefix='y2-notes-') as notes:
                    notes.write(text)
                    notes.flush()
                    gh('release', 'edit', release['tag_name'], '-R', REPO, '--notes-file', notes.name)
    for release in doomed:
        print(f'{"would delete" if dry_run else "deleting"} release {release["tag_name"]} ({release["name"]})')
        if not dry_run:
            gh('release', 'delete', release['tag_name'], '-R', REPO, '--yes')
    return [release['tag_name'] for release in kept], sorted(doomed_tags), moves


# The release text is read on GitHub and inside updaters such as the community Innioasis Updater,
# which flashes the player itself. What only makes sense on the GitHub page (SP Flash Tool steps,
# the file list, how it was tested) sits between these markers, each on a line of its own:
# GitHub hides the comments and an updater that knows them drops what is between them.
# docs/RELEASE-NOTES-TEMPLATE.md is the format.
GITHUB_ONLY = '<!-- github-only -->'
GITHUB_ONLY_END = '<!-- /github-only -->'
UPDATER_LIMIT = 3800  # the Innioasis Updater app shows 4000 characters


def check_notes(notes):
    """Refuse release text whose GitHub-only markers are missing, unbalanced or not on own lines."""
    lines = [line.strip() for line in notes.splitlines()]
    opened = False
    for line in lines:
        if line in (GITHUB_ONLY, GITHUB_ONLY_END):
            if (line == GITHUB_ONLY) == opened:
                raise SystemExit(f'release notes: {line} out of order')
            opened = not opened
        elif 'github-only' in line:
            raise SystemExit(f'release notes: put the marker on a line of its own: {line}')
    if opened:
        raise SystemExit(f'release notes: {GITHUB_ONLY} is never closed')
    if GITHUB_ONLY not in lines:
        raise SystemExit('release notes: mark the install steps and the file list with '
                         f'{GITHUB_ONLY} … {GITHUB_ONLY_END} (docs/RELEASE-NOTES-TEMPLATE.md)')
    # What the Innioasis Updater app shows: it cuts the notes at 4000 characters and hides
    # everything up to a line that starts with the word "Changes" (src/translate.py there).
    shown, hiding = [], False
    for line in notes.splitlines():
        if line.strip() in (GITHUB_ONLY, GITHUB_ONLY_END):
            hiding = line.strip() == GITHUB_ONLY
        elif not hiding:
            shown.append(line)
    if len('\n'.join(shown)) > UPDATER_LIMIT:
        raise SystemExit(f'release notes: the part updaters show is longer than {UPDATER_LIMIT} '
                         'characters; shorten it or move detail into the GitHub-only part')
    if any(re.match(r'\s*[#*_\->\s]*changes\b', line, re.IGNORECASE) for line in shown):
        raise SystemExit('release notes: a line starting with "Changes" makes the Innioasis Updater '
                         'hide everything above it; reword it')


INDEX_URL = f'https://github.com/{REPO}/releases/latest/download/releases.json'


def package_tools():
    """tools/update/package.py (signing and the release index), imported from the project."""
    sys.path.insert(0, str(PROJECT))
    from tools.update import package
    return package


def served(url):
    """The bytes GitHub serves at `url`, or None for a 404."""
    result = subprocess.run(['curl', '-sSL', '--fail-with-body', '-o', '-', '-w', '\\n%{http_code}', url],
                            capture_output=True)
    body, _, code = result.stdout.rpartition(b'\n')
    if code == b'404':
        return None
    if result.returncode or code != b'200':
        raise SystemExit(f'{url}: HTTP {code.decode() or "error"}')
    return body


def current_index():
    """The release index the channel serves now (none before the first one)."""
    raw = served(INDEX_URL)
    return json.loads(raw) if raw else None


def write_index(folder, latest, withdrawn, key):
    """Sign releases.json/.sig into `folder`; the serial is the time, so it only goes forward."""
    package = package_tools()
    serial = int(time.time())
    previous = current_index()
    if previous and previous['serial'] >= serial:
        serial = previous['serial'] + 1
    return package.release_index(folder, latest, key, KEY_ID, serial, withdrawn)


def withdraw(args):
    """Take back a published release: the index lists it as withdrawn (players that checked it are
    told and offered the current one; a download of it is refused), and if it was the newest the
    previous release becomes the one offered again, on GitHub too (older players read releases/latest)."""
    if not args.yes:
        raise SystemExit('withdrawing a release is outward-facing: pass --yes once the owner said so')
    package = package_tools()
    index = current_index()
    if index is None:
        raise SystemExit('the channel has no release index yet')
    releases = [r for r in github_releases() if not r['prerelease']]
    tags = [r['tag_name'] for r in releases]
    if args.tag not in tags:
        raise SystemExit(f'{args.tag}: no such published release')
    gone = {w['sequence'] for w in index.get('withdrawn', [])}

    def entry(tag):
        raw = served(f'https://github.com/{REPO}/releases/download/{tag}/manifest.json')
        if raw is None:
            raise SystemExit(f'{tag}: no manifest.json')
        return package.index_entry(tag, raw)

    target = entry(args.tag)
    if target['sequence'] in gone:
        raise SystemExit(f'{args.tag} is withdrawn already')
    withdrawn = [*index.get('withdrawn', []), dict(sequence=target['sequence'],
                                                   release_version=target['release_version'],
                                                   reason=args.reason)]
    gone.add(target['sequence'])
    latest = index['latest']
    if latest['sequence'] == target['sequence']:
        # The newest release that is still good, older than the withdrawn one.
        candidates = [entry(tag) for tag in tags if tag != args.tag]
        good = [c for c in candidates if c['sequence'] < target['sequence'] and c['sequence'] not in gone]
        if not good:
            raise SystemExit('no earlier release left to offer')
        latest = max(good, key=lambda c: c['sequence'])
    with tempfile.TemporaryDirectory(prefix='y2-release-index-') as folder:
        write_index(folder, latest, withdrawn, args.key)
        if latest['tag'] != index['latest']['tag']:
            gh('release', 'edit', latest['tag'], '-R', REPO, '--latest')
        gh('release', 'upload', latest['tag'], '-R', REPO, '--clobber',
           Path(folder) / 'releases.json', Path(folder) / 'releases.sig')
        if served(INDEX_URL) != (Path(folder) / 'releases.json').read_bytes():
            raise SystemExit('releases/latest does not serve the new index yet')
    body = subprocess.check_output(['gh', 'release', 'view', args.tag, '-R', REPO, '--json', 'body', '--jq',
                                    '.body'], text=True)
    if not body.startswith('**Withdrawn'):
        with tempfile.NamedTemporaryFile('w', suffix='.md', prefix='y2-notes-') as notes:
            notes.write(f'**Withdrawn: {args.reason}** Players no longer install this release.\n\n{body}')
            notes.flush()
            gh('release', 'edit', args.tag, '-R', REPO, '--notes-file', notes.name)
    print(f'withdrew {args.tag} (sequence {target["sequence"]}); offered: {latest["tag"]}')


def publish(args):
    if not args.yes:
        raise SystemExit('publishing is outward-facing: pass --yes once the owner said to publish')
    release = OUT / f'release-{args.label}'
    summary = json.loads((release / 'summary.json').read_text())
    tag = f'baseline-{args.label}'
    for repo in (PROJECT, REBORN):
        if git(repo, 'status', '--porcelain'):
            raise SystemExit(f'{repo.name}: uncommitted changes')
    if git(REBORN, 'rev-parse', 'HEAD') != summary['reborn_commit']:
        raise SystemExit('Y2Reborn HEAD is not the built commit')
    build = summary['linux_commit']
    subprocess.run(['git', 'merge-base', '--is-ancestor', build, 'HEAD'], cwd=PROJECT, check=True)
    after = git(PROJECT, 'diff', '--name-only', build, 'HEAD').split()
    if any(not (name.startswith('docs/') or name == 'readme.md') for name in after):
        raise SystemExit(f'Y2Linux changed more than documentation since the build: {after}')

    # The signed release index: this release on offer, the withdrawn ones carried over. Players pin
    # its tag and manifest (docs/architecture/platform-update-v1.md).
    previous = current_index()
    package = package_tools()
    latest = package.index_entry(tag, (release / 'assets/manifest.json').read_bytes())
    write_index(release / 'assets', latest, (previous or {}).get('withdrawn', []), args.key)
    # Every release carries all its files, the source archives included: one that links another release's
    # copy loses its sources when that release is pruned (github-prune).
    upload = sorted((release / 'assets').iterdir())
    notes = Path(args.notes).read_text().rstrip('\n')
    check_notes(notes)
    notes_file = release / 'release-notes.md'
    notes_file.write_text(notes + '\n')

    message = f'{args.title} (Baseline {args.label})\n\n{Path(args.notes).read_text().split(chr(10) + chr(10))[0]}'
    for repo in (PROJECT, REBORN):
        if subprocess.run(['git', 'rev-parse', '-q', '--verify', f'refs/tags/{tag}'], cwd=repo,
                          capture_output=True).returncode:
            subprocess.run(['git', 'tag', '-a', tag, '-m', message], cwd=repo, check=True)
        subprocess.run(['git', 'push', 'origin', 'main', tag], cwd=repo, check=True)
    subprocess.run(['gh', 'release', 'create', tag, '-R', REPO, '--title', args.title, '--notes-file', notes_file,
                    '--latest', *upload], check=True)
    served_manifest = subprocess.run(['curl', '-sSL', f'https://github.com/{REPO}/releases/latest/download/manifest.json'],
                            capture_output=True, check=True).stdout
    if served_manifest != (release / 'assets/manifest.json').read_bytes():
        raise SystemExit('releases/latest does not serve this manifest yet')
    if served(INDEX_URL) != (release / 'assets/releases.json').read_bytes():
        raise SystemExit('releases/latest does not serve this release index yet')
    (release / 'published.json').write_text(json.dumps({'tag': tag, 'title': args.title}) + '\n')
    print(f'published {tag}: uploaded {len(upload)}; latest serves it')
    prune_github(args.keep_github)
    # This release is now the base of the next update: the base it replaces goes from out/ as well.
    prune(args.keep)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('bump', help='set the release identity in both repositories')
    p.add_argument('--version', required=True)
    p.add_argument('--sequence', type=int, help='update sequence (default: previous + 100)')
    p = sub.add_parser('build', help='build, check, sign and assemble a release (local only)')
    p.add_argument('--label', required=True, help='baseline number, e.g. 52')
    p.add_argument('--clean', action='store_true', help='rebuild the workspace out/build from scratch')
    p.add_argument('--base-package', type=Path, help='sealed update package of the previous release')
    p.add_argument('--key', type=Path, default=KEY)
    p.add_argument('--notes', default='', help='notes inside the signed manifest')
    p.add_argument('--keep', type=int, default=2, help='release outputs kept afterwards')
    p.add_argument('--no-prune', action='store_true', help='keep every older output this time')
    p = sub.add_parser('prune', help='remove all but the newest builds and release outputs')
    p.add_argument('--keep', type=int, default=2)
    p.add_argument('--dry-run', action='store_true')
    sub.add_parser('sync-contract', help="copy Y2Linux's y2p-contract crate into Y2Reborn")
    p = sub.add_parser('publish', help='tag, push and create the GitHub release')
    p.add_argument('--label', required=True)
    p.add_argument('--title', required=True)
    p.add_argument('--notes', required=True, help='release notes (Markdown file)')
    p.add_argument('--keep-github', type=int, default=GITHUB_KEEP, help='GitHub releases kept afterwards')
    p.add_argument('--keep', type=int, default=2, help='release outputs kept in out/ afterwards')
    p.add_argument('--key', type=Path, default=KEY, help='signs the release index')
    p.add_argument('--yes', action='store_true')
    p = sub.add_parser('withdraw', help='take back a published release (signed index; previous one offered)')
    p.add_argument('--tag', required=True, help='e.g. baseline-296')
    p.add_argument('--reason', required=True, help='one line, shown on the release page')
    p.add_argument('--key', type=Path, default=KEY)
    p.add_argument('--yes', action='store_true')
    p = sub.add_parser('github-prune', help='delete all but the newest GitHub releases (git tags stay)')
    p.add_argument('--keep', type=int, default=GITHUB_KEEP)
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--yes', action='store_true')
    args = parser.parse_args()
    if args.command == 'prune':
        prune(args.keep, args.dry_run)
        return
    if args.command == 'github-prune':
        if not (args.dry_run or args.yes):
            raise SystemExit('deleting GitHub releases is outward-facing: '
                             'pass --dry-run, or --yes once the owner said so')
        prune_github(args.keep, args.dry_run)
        return
    {'bump': bump, 'build': build, 'publish': publish, 'sync-contract': sync_contract,
     'withdraw': withdraw}[args.command](args)


if __name__ == '__main__':
    main()
