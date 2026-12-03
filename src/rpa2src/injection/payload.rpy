# rpa2src injector (https://github.com/osp54/rpa2src). Plain text on purpose: read it.
#
# rpa2src put this file into the game folder and launched the game. When the game starts,
# after the game's own init code has set up its loaders, this block runs once:
#
#   1. for every compiled script the game loads, it reads it the way the engine does
#      (renpy.loader.load / read_rpyc_data / loads, or load_file on Ren'Py before 6.99:
#      the game's own versions if it replaced them) and writes it as a standard .rpyc
#      into the dump folder;
#   2. for the files listed in request.json, it reads them through renpy.loader.load
#      (and so through the game's file_open_callback) and copies them into the dump;
#   3. it writes manifest.json and DONE, and closes the game before the main menu.
#
# It does nothing if DONE already exists. rpa2src deletes this file (and the .rpyc the
# game compiles from it) when it is done, also when it is interrupted.
#
# Dump folder: @@DUMP_PATH@@

init 999 python hide:

    import json as _json
    import os as _os
    import sys as _sys
    import traceback as _traceback

    _DUMP = _json.loads(@@DUMP_JSON@@)

    def _rpa2src_inject(dump):
        # Imported again here: Ren'Py 6.18 runs `python hide:` with separate locals, so
        # nested functions do not see the block's names.
        import json as _json
        import os as _os
        import struct as _struct
        import sys as _sys
        import time as _time
        import traceback as _traceback
        import zlib as _zlib

        if _os.path.exists(_os.path.join(dump, "DONE")):
            return
        with open(_os.path.join(dump, "request.json"), "rb") as f:
            request = _json.loads(f.read().decode("utf-8"))

        progress = open(_os.path.join(dump, "progress.ndjson"), "ab")

        def event(kind, **data):
            data["type"] = kind
            progress.write((_json.dumps(data) + "\n").encode("utf-8"))
            progress.flush()

        def safe_join(root, name):
            parts = [p for p in name.replace("\\", "/").split("/")
                     if p not in ("", ".", "..") and ":" not in p]
            if not parts:
                raise ValueError("bad name %r" % (name,))
            path = _os.path.join(root, *parts)
            parent = _os.path.dirname(path)
            if not _os.path.isdir(parent):
                _os.makedirs(parent)
            return path

        def load(name):
            try:
                return renpy.loader.load(name, tl=False)
            except TypeError:  # Ren'Py < 7.4: no tl argument
                return renpy.loader.load(name)

        # The engine's own pickler (it knows how to reduce its objects). Ren'Py 8 has
        # renpy.compat.pickle.PROTOCOL and dumps(obj); before that the module is plain
        # (c)pickle, whose default protocol cannot pickle __slots__ classes.
        try:
            import renpy.compat.pickle as _pickle
        except Exception:
            try:
                import cPickle as _pickle
            except ImportError:
                import pickle as _pickle
        if hasattr(_pickle, "PROTOCOL"):
            _dumps = _pickle.dumps
        else:
            def _dumps(obj):
                return _pickle.dumps(obj, 2)

        def container(payload):
            # RPC2: header, slot table (slot 1, end marker), zlib data.
            header = b"RENPY RPC2"
            body = _zlib.compress(payload, 3)
            start = len(header) + 12 * 2
            table = _struct.pack("<III", 1, start, len(body)) + _struct.pack("<III", 0, 0, 0)
            return header + table + body

        version = getattr(renpy, "version_only", None) or renpy.version()
        if version.startswith("Ren'Py "):
            version = version[len("Ren'Py "):]
        manifest = {
            "schema": "rpa2src.dump/1",
            "renpy": version,
            "python": _sys.version.split()[0],
            "scripts": [],
            "files": [],
            "errors": [],
        }
        started = _time.time()

        # -- 1. compiled scripts ---------------------------------------------------------
        script = renpy.game.script
        commondir = _os.path.normpath(renpy.config.commondir or "") if getattr(
            renpy.config, "commondir", None) else None
        loads = renpy.script.loads
        pairs = [(fn, d, ".rpyc") for fn, d in script.script_files]
        pairs += [(fn, d, ".rpymc") for fn, d in getattr(script, "module_files", [])]
        pairs = [(fn, d, ext) for fn, d, ext in pairs
                 if not (d is not None and commondir and _os.path.normpath(d) == commondir)
                 and not fn.replace("\\", "/").split("/")[-1].startswith("zzz_rpa2src_")]
        event("stage", stage="scripts", total=len(pairs))
        # Ren'Py before the RPC2 container (6.18-6.99.x) has no read_rpyc_data: its
        # Script.load_file(dir, name) reads and unpickles a compiled file in one go.
        read_rpyc = getattr(script, "read_rpyc_data", None)
        for i, (fn, d, ext) in enumerate(pairs):
            name = fn + ext
            try:
                if d is not None and not _os.path.exists(_os.path.join(d, name)):
                    continue
                if read_rpyc is None:
                    loaded = script.load_file(d, name)
                    if not loaded or loaded[0] is None:
                        raise Exception("the engine could not load it")
                    payload = _dumps(tuple(loaded))
                    with open(safe_join(_os.path.join(dump, "scripts"), name), "wb") as out:
                        out.write(container(payload))
                    manifest["scripts"].append({"name": name, "slot": 0})
                    event("item", stage="scripts", name=name, done=i + 1)
                    continue
                if d is None:
                    f = load(name)
                else:
                    f = open(_os.path.join(d, name), "rb")
                try:
                    slot = 1
                    data = read_rpyc(f, 1)
                    if data is None:
                        f.seek(0)
                        slot = 2
                        data = read_rpyc(f, 2)
                finally:
                    f.close()
                if data is None:
                    raise Exception("no readable slot")
                payload = _dumps(loads(data))
                with open(safe_join(_os.path.join(dump, "scripts"), name), "wb") as out:
                    out.write(container(payload))
                manifest["scripts"].append({"name": name, "slot": slot})
                event("item", stage="scripts", name=name, done=i + 1)
            except Exception:
                manifest["errors"].append({"name": name, "error": _traceback.format_exc()})
                event("error", stage="scripts", name=name)

        # -- 2. files --------------------------------------------------------------------
        names = list(request.get("files", []))
        if request.get("all_files") or request.get("missing_files"):
            known = set(n.lower() for n in request.get("known", []))
            for d, fn in renpy.loader.listdirfiles():
                if d is not None and commondir and _os.path.normpath(d) == commondir:
                    continue
                low = fn.lower()
                if low.endswith((".rpy", ".rpyc", ".rpym", ".rpymc", ".rpyb", ".rpa", ".rpi")):
                    continue
                if low.startswith(("saves/", "cache/")) or low.startswith("zzz_rpa2src_"):
                    continue
                if request.get("all_files") or low not in known:
                    names.append(fn)
        seen = set()
        names = [n for n in names if not (n.lower() in seen or seen.add(n.lower()))]
        event("stage", stage="files", total=len(names))
        for i, name in enumerate(names):
            try:
                src = load(name)
                size = 0
                try:
                    with open(safe_join(_os.path.join(dump, "files"), name), "wb") as out:
                        while True:
                            chunk = src.read(1 << 20)
                            if not chunk:
                                break
                            out.write(chunk)
                            size += len(chunk)
                finally:
                    src.close()
                manifest["files"].append({"name": name, "size": size})
                event("item", stage="files", name=name, done=i + 1, size=size)
            except Exception:
                manifest["errors"].append({"name": name, "error": _traceback.format_exc()})
                event("error", stage="files", name=name)

        # -- 3. done ---------------------------------------------------------------------
        manifest["seconds"] = round(_time.time() - started, 3)
        with open(_os.path.join(dump, "manifest.json"), "wb") as f:
            f.write(_json.dumps(manifest, indent=2).encode("utf-8"))
        with open(_os.path.join(dump, "DONE"), "wb") as f:
            f.write(b"ok\n")
        event("done")
        progress.close()

    try:
        _rpa2src_inject(_DUMP)
    except Exception:
        try:
            with open(_os.path.join(_DUMP, "FAILED"), "wb") as _f:
                _f.write(_traceback.format_exc().encode("utf-8"))
        except Exception:
            pass

    # Close the game right away: no main menu, no saves, no persistent data written.
    if not _os.environ.get("RPA2SRC_INJECT_KEEP_RUNNING"):
        _sys.stdout.flush()
        _sys.stderr.flush()
        _os._exit(0)
