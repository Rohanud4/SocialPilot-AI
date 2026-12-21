"""Run with the project virtual environment in a fresh clone, before startup."""
import base64
import io
import zipfile
from getpass import getpass
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def unpack(blob, key, root):
    data = AESGCM(base64.urlsafe_b64decode(key)).decrypt(
        blob[:12], blob[12:], b"SocialPilot-AI-v1"
    )
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        targets = {}
        for name in archive.namelist():
            path = (root / name).resolve()
            if not path.is_relative_to(root.resolve()) or path.exists() or path in targets:
                raise SystemExit("Use a fresh clone. Refusing to overwrite files.")
            targets[path] = name
        if archive.testzip():
            raise SystemExit("Archive integrity check failed.")
        for path, name in targets.items():
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as out:
                out.write(archive.read(name))
    return len(targets)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    blob = (root / "private-backup.enc").read_bytes()
    try:
        count = unpack(blob, getpass("Transfer key: ").strip(), root)
    except (InvalidTag, ValueError):
        raise SystemExit("Wrong key or damaged backup.") from None
    print(f"Restored {count} files. Review live automation settings before startup.")
