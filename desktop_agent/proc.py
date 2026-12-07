"""Sandboxed command execution + process management for development workflows.
No shell is ever used (argv only). Defense in depth: the device allows only executables the user listed in `allowed_commands`,
refuses commands the policy classifies as dangerous, confines cwd to allowed folders, scrubs secrets from the environment,
caps output, enforces timeouts and kills the whole process tree on timeout or cancel."""
import os, shutil, subprocess, sys, threading, time
from .files import SafeFiles, ScopeError

PROTECTED = {"system", "svchost", "csrss", "explorer", "winlogon", "services", "lsass", "wininit", "smss", "init", "systemd", "launchd", "kernel_task", "dwm"}
SECRET_ENV = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "COOKIE")
MAX_OUT = 64 * 1024

def scrub_env(env=None):
    return {k: v for k, v in (env or os.environ).items() if not any(s in k.upper() for s in SECRET_ENV)}

def kill_tree(pid):
    try:
        import psutil
        p = psutil.Process(pid)
        for c in p.children(recursive=True):
            try: c.kill()
            except Exception: pass
        p.kill()
    except Exception: pass

class CommandRunner:
    def __init__(self, allowed_commands, files: SafeFiles, cancel: threading.Event, memory_mb=2048):
        self.allowed = [a.lower() for a in allowed_commands]; self.files, self.cancel, self.mem = files, cancel, memory_mb
        self.started: dict[int, dict] = {}

    def _exe_name(self, argv):
        import re
        return re.sub(r"\.(exe|cmd|bat|com)$", "", os.path.basename(argv[0]).lower())

    def _trusted_exe(self, argv0, name):
        exe = shutil.which(argv0) or argv0
        explicit = bool(os.path.dirname(argv0)) or (len(argv0) > 1 and argv0[1] == ":") or argv0.startswith(("/", "\\"))
        if explicit:
            trusted = {os.path.realpath(p).lower() for p in (shutil.which(name), sys.executable) if p}
            if os.path.realpath(exe).lower() not in trusted:
                raise PermissionError("explicit executable paths must resolve to the allow-listed command")
        return exe

    def run(self, argv, cwd, timeout=60, stdin_text=None):
        from oni.authz import classify_command
        risk, why = classify_command(argv)
        if risk == "D": raise PermissionError(f"refused: {why}")
        name = self._exe_name(argv)
        if name not in self.allowed: raise PermissionError(f"executable not allowed on this device: {argv[0]}")
        cwd = self.files.check(cwd)
        if not os.path.isdir(cwd): raise FileNotFoundError("cwd is not a directory")
        exe = self._trusted_exe(argv[0], name)
        kw = {}
        if sys.platform == "win32": kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            import resource
            def limits():
                os.setsid(); resource.setrlimit(resource.RLIMIT_AS, (self.mem * 1024 * 1024, self.mem * 1024 * 1024)); resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            kw["preexec_fn"] = limits
        t0 = time.time(); p = subprocess.Popen([exe] + list(argv[1:]), cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE if stdin_text else subprocess.DEVNULL,
                                               env={**scrub_env(), "PYTHONDONTWRITEBYTECODE": "1"}, shell=False, **kw)   # no stale .pyc when files are edited within the same second
        self.started[p.pid] = {"argv0": argv[0], "started": t0}
        buf = bytearray(); trunc = [False]
        def pump():
            for chunk in iter(lambda: p.stdout.read(4096), b""):
                if len(buf) < MAX_OUT: buf.extend(chunk[:MAX_OUT - len(buf)])
                else: trunc[0] = True
        th = threading.Thread(target=pump, daemon=True); th.start()
        if stdin_text:
            try: p.stdin.write(stdin_text.encode()); p.stdin.close()
            except Exception: pass
        timed_out = cancelled = False
        while p.poll() is None:
            if self.cancel.is_set(): cancelled = True; kill_tree(p.pid); break
            if time.time() - t0 > timeout: timed_out = True; kill_tree(p.pid); break
            time.sleep(0.05)
        try: p.wait(5)
        except Exception: kill_tree(p.pid)
        th.join(2); self.started.pop(p.pid, None)
        return {"exit_code": p.returncode, "output": buf.decode("utf-8", "replace"), "truncated": trunc[0], "timed_out": timed_out, "cancelled": cancelled, "duration": round(time.time() - t0, 2)}

    def list(self, limit=200):
        import psutil
        out = []
        for p in psutil.process_iter(["pid", "name", "memory_info"]):
            try: out.append({"pid": p.info["pid"], "name": p.info["name"], "mem_mb": round((p.info["memory_info"].rss if p.info["memory_info"] else 0) / 1e6, 1), "started_by_oni": p.info["pid"] in self.started})
            except Exception: pass
        return sorted(out, key=lambda x: -x["mem_mb"])[:limit]

    def stop(self, pid, anyproc=False):
        import psutil
        pr = psutil.Process(int(pid)); name = pr.name().lower().rsplit(".", 1)[0]
        if name in PROTECTED or int(pid) in (0, 1, os.getpid()): raise PermissionError(f"refusing to stop protected process '{name}'")
        if int(pid) not in self.started and not anyproc: raise PermissionError("only processes started by ONI can be stopped without explicit approval")
        kill_tree(int(pid)); return True

    def vscode_open(self, path, goto=None):
        from oni.authz import classify_command
        target = self.files.check(path); code = shutil.which("code") or shutil.which("code.cmd")
        if not code: raise FileNotFoundError("VS Code CLI ('code') not found on PATH")
        argv = [code, "--reuse-window"] + (["--goto", f"{target}:{goto}"] if goto else [target])
        subprocess.Popen(argv, env=scrub_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, shell=False); return {"opened": target}
