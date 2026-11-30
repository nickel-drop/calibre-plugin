"""Makes dist/NickelDrop.zip, which calibre installs (Preferences, Plugins, Load plugin from file)."""
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def build(out=ROOT / 'dist' / 'NickelDrop.zip'):
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in sorted((ROOT / 'plugin').rglob('*')):
            if f.suffix in ('.py', '.txt', '.png'):
                # A fixed date: the same files make the same ZIP.
                info = zipfile.ZipInfo(f.relative_to(ROOT / 'plugin').as_posix(), (2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                z.writestr(info, f.read_bytes())
    return out


if __name__ == '__main__':
    print(build())
