"""Sign verified native artifacts offline. No production connection or key creation."""
import argparse
import hashlib
from pathlib import Path
import sys

from nacl.signing import SigningKey

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from runner import workspace_update as up
from runner.desktop_release import INSTALLERS


def publish(directory, key):
    if bytes(key.verify_key) != up.PUBLIC:
        raise ValueError("发布密钥与助手内置公钥不匹配")
    for system, name in INSTALLERS.items():
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(name)
        data = up.metadata(system, up.VERSION, path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
        raw = up.sign(data, key)
        if up.verify(raw, system, '0.0.0') != data:
            raise ValueError(name)
        (directory / (system + '.json')).write_bytes(raw)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('directory', type=Path)
    parser.add_argument('--key', type=Path, default=Path.home()/'.config/kasi-one/release/desktop-ed25519.key')
    args = parser.parse_args()
    if args.key.is_symlink() or args.key.stat().st_mode & 0o077:
        raise SystemExit('签名密钥应仅发布账号可读')
    publish(args.directory, SigningKey(args.key.read_bytes()))
