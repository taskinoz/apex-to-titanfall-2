"""One read-only transfer observation, for the scheduled Skulltown watcher.

File sizes and modification times are sampled without hashing or copying game
assets. A quiet directory alone is insufficient: the bake and material project
must both be present. State is kept outside the incoming transfer directory.
"""
import argparse
import hashlib
import json
from pathlib import Path
import time


def observe(root, state, quiet_seconds=900, now=None):
    root, state = Path(root), Path(state)
    now = time.time() if now is None else now
    old = json.loads(state.read_text()) if state.exists() else {}
    if old and old.get('root') != str(root.resolve()):
        raise ValueError('State belongs to another transfer root')
    digest = hashlib.sha256()
    count, total = 0, 0
    errors = []
    files = []
    try:
        files = sorted(p for p in root.rglob('*') if p.is_file())
        for path in files:
            try:
                stat = path.stat()
                digest.update(json.dumps([path.relative_to(root).as_posix(), stat.st_size,
                                          stat.st_mtime_ns]).encode())
                count += 1
                total += stat.st_size
            except OSError as error:
                errors.append(str(error))
    except OSError as error:
        errors.append(str(error))
    required = [
        'skulltown/scene.json', 'skulltown/bake.json',
        'skulltown/bake-triangles.bin', 'skulltown/bake-jobs.bin',
        'skulltown/bake-casters.bin',
        'level-paks/mp_skulltown/merged/build.json',
    ]
    missing = []
    for name in required:
        try:
            if not (root/name).is_file() or (root/name).stat().st_size == 0:
                missing.append(name)
        except OSError:
            missing.append(name)
    if not (root/'level-paks/mp_skulltown/merged/assets').is_dir():
        missing.append('level-paks/mp_skulltown/merged/assets/')
    partials = [p.relative_to(root).as_posix() for p in files
                if p.suffix.lower() in ('.download', '.part', '.crdownload')]
    fingerprint = digest.hexdigest()
    unchanged = fingerprint == old.get('fingerprint') and not errors
    last_change = old['last_change'] if unchanged else now
    quiet = max(0, now-last_change)
    result = dict(root=str(root.resolve()), observed_at=now,
                  started_at=old.get('started_at', now), last_change=last_change,
                  fingerprint=fingerprint, files=count, bytes=total,
                  quiet_seconds=quiet, missing=missing, partial_files=len(partials), errors=errors,
                  status='ready' if not missing and not partials and not errors and quiet >= quiet_seconds else 'copying')
    # Preserve scheduler identity so a resumed run can stop its own schedule.
    if 'scheduled_task_id' in old:
        result['scheduled_task_id'] = old['scheduled_task_id']
    state.parent.mkdir(parents=True, exist_ok=True)
    temporary = state.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2)+'\n')
    temporary.replace(state)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--quiet-minutes', type=float, default=15)
    args = parser.parse_args()
    print(json.dumps(observe(args.root, args.state, args.quiet_minutes*60), indent=2))
