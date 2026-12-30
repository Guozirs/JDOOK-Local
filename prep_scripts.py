# -*- coding: utf-8 -*-
"""Assemble app assets: decrypted JDOOOK scripts + local-only shims/patches."""

import json
import os
import re
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "jdook_plain")
SHIM = os.path.join(HERE, "pyshim")
DST = os.path.join(HERE, "app", "src", "main", "assets", "jdook")


def replace_def(src: str, name: str, new_code: str) -> str:
    lines = src.splitlines(keepends=True)
    start = None
    for i, ln in enumerate(lines):
        if ln.startswith("def %s(" % name):
            start = i
            break
    if start is None:
        raise RuntimeError("function not found: " + name)
    end = len(lines)
    for j in range(start + 1, len(lines)):
        ln = lines[j]
        if ln and not ln[0].isspace() and not ln.lstrip().startswith("#"):
            end = j
            break
    return "".join(lines[:start]) + new_code.rstrip("\n") + "\n\n\n" + "".join(lines[end:])


AES_COMMON = '''def aes_box(data: str, decrypt: bool) -> str:
    from aesbox import aes_box_b64
    try:
        return aes_box_b64(data, AES_KEY, AES_IV, decrypt)
    except Exception as exc:
        raise ApiError(f"加密失败: {exc}") from exc
'''

AES_HEX = '''def aes_box(data: str, decrypt: bool) -> str:
    from aesbox import aes_box_b64, aes_box_hex_decrypt
    try:
        if decrypt:
            return aes_box_hex_decrypt(data, AES_KEY, AES_IV)
        return aes_box_b64(data, AES_KEY, AES_IV, False)
    except Exception as exc:
        raise ApiError(f"加密失败: {exc}") from exc
'''

AES_NYGF = '''def aes_box(data: str, key: str, iv: str, decrypt: bool) -> str:
    from aesbox import aes_box_b64, aes_box_hex_decrypt, aes_box_hex_encrypt
    if len(key) != 16 or len(iv) != 16:
        raise ApiError("会话密钥长度不对")
    try:
        if decrypt:
            return aes_box_hex_decrypt(data, key, iv)
        return aes_box_hex_encrypt(data, key, iv)
    except Exception as exc:
        raise ApiError(f"加密失败: {exc}") from exc
'''

ZELDA = '''def zelda_body(rpk: str, payload: str, stamp: str) -> Dict[str, str]:
    from aesbox import zelda
    try:
        data = zelda(rpk, payload, stamp)
    except Exception as exc:
        raise ApiError(f"zelda 加密失败: {exc}") from exc
    return {
        "charmander": str(data.get("charmander") or ""),
        "squirtle": str(data.get("squirtle") or ""),
        "bulbasaur": str(data.get("bulbasaur") or ""),
    }
'''

GENTOKEN_SIGNER = '''def make_h5st_signer(app_id: str = None, client_version: str = "16.1.50",
                     page_url: str = None, timeout: int = 90):
    try:
        from jd_h5st_app import H5stApp, DEFAULT_APP_ID, DEFAULT_PAGE
    except ImportError as exc:
        raise SystemExit("找不到 h5st 签名器（jd_h5st_app.py）：%s" % exc)

    signer = H5stApp(timeout=timeout)
    app_id = app_id or DEFAULT_APP_ID
    page_url = page_url or DEFAULT_PAGE

    def sign(payload: dict) -> dict:
        h5st = signer.sign(
            payload.get("functionId", "genToken"),
            payload.get("body", "{}"),
            payload.get("appid", "jd-cphdeveloper-m"),
            app_id,
            payload.get("client", "apple"),
            payload.get("clientVersion", client_version),
            page_url,
            True,
        )
        return {"h5st": h5st}

    return sign
'''

YJWC_RUN_TASK = '''def run_task(filename: str, pins: Sequence[str], log_dir: str, progress: str = "") -> Tuple[int, str]:
    import jdlocal
    here = os.path.dirname(os.path.abspath(__file__))
    updates = {
        "PYTHONUNBUFFERED": "1",
        "JD_ONLY_PINS": "&".join(pins),
        "JD_ONEKEY_SESSION": "1",
    }
    if progress:
        updates["JD_ONEKEY_PROGRESS"] = progress
    old_env = {key: os.environ.get(key) for key in updates}
    os.environ.update(updates)
    handle = None
    if log_dir:
        now = datetime.now(EARNINGS_TZ)
        stamp = now.strftime("%Y-%m-%d-%H-%M-%S-") + f"{int(now.microsecond / 1000):03d}"
        try:
            os.makedirs(log_dir, exist_ok=True)
            handle = open(os.path.join(log_dir, stamp + ".log"), "w", encoding="utf-8", newline="\\n")
        except OSError as exc:
            print(f"日志没有写下: {exc}")
            handle = None
    captured: List[str] = []
    parent_out = sys.stdout

    class _Tee:
        def write(self, text):
            captured.append(text)
            if _show_child_line(text):
                try:
                    parent_out.write(text)
                    parent_out.flush()
                except Exception:
                    pass
            if handle is not None:
                try:
                    handle.write(text)
                except Exception:
                    pass
            return len(text)

        def flush(self):
            try:
                parent_out.flush()
            except Exception:
                pass

    code = 0
    try:
        jdlocal.run_child(os.path.join(here, filename), _Tee())
    except SystemExit as exc:
        raw = exc.code
        if raw is None:
            code = 0
        elif isinstance(raw, int):
            code = raw
        else:
            code = int(raw) if str(raw).lstrip("-").isdigit() else 1
    except BaseException as exc:
        code = 1
        try:
            sys.stdout.write("子任务异常: %s\\n" % exc)
        except Exception:
            pass
    finally:
        if handle is not None:
            handle.close()
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return code, "".join(captured)
'''

PROXY_ONCE_NEW = '''        def once():
            proxy = self.proxies()
            if proxy:
                kwargs["proxies"] = proxy
            else:
                kwargs.pop("proxies", None)
            return requests.request(method, url, **kwargs)
'''

PROXY_ONCE_OLD = '''        def once():
            proxy = self.proxies()
            if proxy:
                kwargs["proxies"] = proxy
            else:
                kwargs.pop("proxies", None)
            if str(url).lower().startswith("https://") and not plain:
                folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "utils")
                source = os.path.join(folder, "ja4_client.py")
                if os.path.isfile(source) and folder not in sys.path:
                    with open(source, "r", encoding="utf-8") as handle:
                        head = handle.read(400)
                    if "from _boot import run" not in head:
                        sys.path.insert(0, folder)
                from ja4_client import request as ja4_request
                return ja4_request(method, url, **kwargs)
            return requests.request(method, url, **kwargs)
'''


SAVE_PROFILE = '''_PROFILE_SAVE_LOCK = threading.Lock()


def save_profile(profile: DeviceProfile) -> str:
    with _PROFILE_SAVE_LOCK:
        os.makedirs(ACCOUNT_CACHE_DIR, exist_ok=True)
        path = _cache_path(profile.pt_pin)
        temporary = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(profile.to_dict(), handle, ensure_ascii=False, indent=2)
        try:
            os.replace(temporary, path)
        except OSError:
            try:
                os.remove(temporary)
            except OSError:
                pass
            raise
        return path
'''

def main():
    if os.path.isdir(DST):
        shutil.rmtree(DST)
    os.makedirs(DST)
    for name in sorted(os.listdir(SRC)):
        if name.endswith(".py"):
            shutil.copyfile(os.path.join(SRC, name), os.path.join(DST, name))
    shutil.copyfile(os.path.join(HERE, "..", "jdook", "proxy_pool.py"), os.path.join(DST, "proxy_pool.py"))
    for name in ("edge_bridge.py", "jd_h5st_app.py", "author_tasks.py", "aesbox.py", "jdlocal.py"):
        shutil.copyfile(os.path.join(SHIM, name), os.path.join(DST, name))

    def patch(fname, old, new, count=1):
        path = os.path.join(DST, fname)
        text = open(path, encoding="utf-8").read()
        if text.count(old) < count:
            raise RuntimeError("patch target missing in %s: %r" % (fname, old[:60]))
        text = text.replace(old, new, count)
        open(path, "w", encoding="utf-8", newline="\n").write(text)

    def patch_def(fname, func, code):
        path = os.path.join(DST, fname)
        text = open(path, encoding="utf-8").read()
        text = replace_def(text, func, code)
        open(path, "w", encoding="utf-8", newline="\n").write(text)

    patch("proxy_pool.py", PROXY_ONCE_OLD, PROXY_ONCE_NEW)
    patch_def("CommonUtils.py", "aes_box", AES_COMMON)
    patch_def("jd_lgjsh.py", "aes_box", AES_HEX)
    patch_def("jd_nygf.py", "aes_box", AES_NYGF)
    patch_def("jd_sssp.py", "zelda_body", ZELDA)
    patch_def("jd_xszq.py", "zelda_body", ZELDA)
    patch_def("jd_gentoken.py", "make_h5st_signer", GENTOKEN_SIGNER)
    patch_def("jd_yjwc.py", "run_task", YJWC_RUN_TASK)
    patch_def("account_common.py", "save_profile", SAVE_PROFILE)

    tasks = []
    for name in sorted(os.listdir(DST)):
        if not (name.startswith("jd_") and name.endswith(".py")):
            continue
        head = open(os.path.join(DST, name), encoding="utf-8", errors="replace").read(4000)
        m = re.search(r"new Env\(\s*['\"](.+?)['\"]\s*\)", head)
        if not m:
            continue
        ver = re.search(r"版本：(\d{8})", head)
        if name == "jd_yjwc.py":
            group = "oneclick"
        elif name in ("jd_beans_7days_new.py", "jd_sytj.py"):
            group = "stats"
        else:
            group = "bean"
        tasks.append({"file": name, "name": m.group(1).strip(), "ver": ver.group(1) if ver else "", "group": group})
    assets_dir = os.path.dirname(DST)
    with open(os.path.join(assets_dir, "tasks.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(tasks, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    print("prepared", len(os.listdir(DST)), "files in", DST, "and", len(tasks), "tasks")


if __name__ == "__main__":
    main()
