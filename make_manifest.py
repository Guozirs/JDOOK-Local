# -*- coding: utf-8 -*-
"""扫描 app/src/main/assets，生成 cloud/manifest.json（App 云更新用的文件清单）。

用法：
    python make_manifest.py 1.0.2
版本号只在脚本有改动时递增；App 按每个文件的 sha256 判断要不要真正下载。
"""

import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "app", "src", "main", "assets")
OUT = os.path.join(HERE, "cloud", "manifest.json")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    version = sys.argv[1] if len(sys.argv) > 1 else "1.0.1"
    files = {}
    tasks = os.path.join(ASSETS, "tasks.json")
    if os.path.isfile(tasks):
        files["tasks.json"] = sha256(tasks)
    jdook = os.path.join(ASSETS, "jdook")
    for name in sorted(os.listdir(jdook)):
        if name.endswith(".py"):
            files["jdook/" + name] = sha256(os.path.join(jdook, name))
    manifest = {
        "version": version,
        "repo": "Guozirs/JDOOK-Local",
        "base": "app/src/main/assets/",
        "files": files,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")
    print("wrote %s: %d files, version %s" % (OUT, len(files), version))


if __name__ == "__main__":
    main()
