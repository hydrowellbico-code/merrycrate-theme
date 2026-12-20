"""Zip theme/ into merrycrate-theme-1.0.0.zip at the project root (local file, upload it yourself in the Shopify admin).

    python -I tools/build_zip.py [--theme <dir>] [--out <zip>]

Only assets, config, layout, locales, sections, snippets and templates go in the zip."""
import argparse
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOLDERS = ("assets", "config", "layout", "locales", "sections", "snippets", "templates")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--theme", default=os.path.join(ROOT, "theme"))
    ap.add_argument("--out", default=os.path.join(ROOT, "merrycrate-theme-1.0.0.zip"))
    a = ap.parse_args()
    theme = os.path.abspath(a.theme)
    missing = [f for f in ("layout", "config", "templates", "sections") if not os.path.isdir(os.path.join(theme, f))]
    if missing:
        print(f"Dossier(s) manquant(s) dans {theme} : {', '.join(missing)}")
        return 1
    tmp = a.out + ".tmp"
    count = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for folder in FOLDERS:
            base = os.path.join(theme, folder)
            if not os.path.isdir(base):
                continue
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                for name in sorted(filenames):
                    if name.startswith(".") or name in ("Thumbs.db", "desktop.ini"):
                        continue
                    full = os.path.join(dirpath, name)
                    z.write(full, os.path.relpath(full, theme).replace("\\", "/"))
                    count += 1
    os.replace(tmp, a.out)
    print(f"{a.out} : {count} fichiers ({os.path.getsize(a.out) // 1024} Ko)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
