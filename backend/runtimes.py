"""llama.cpp runtimes for each GPU vendor, downloaded on first run (plans/hardware-scaling.md).

PrismML's fork is needed for the Ternary Bonsai files; it tracks mainline llama.cpp, so the same runtime serves every
other model too. One pinned release, one folder per backend under <data>/runtimes, each zip checked against the
SHA-256 GitHub publishes for it.

  installed(backend)        its llama-server.exe is in place
  install(backend, progress)  download, verify, unpack (SYCL overlays the CPU package, as PrismML documents)
  devices(backend)          what that runtime can use: [{id, name, total_mib, free_mib}] from --list-devices
  pick_device(devs, gpu)    the device to pass with --device (a laptop's integrated GPU is listed too)
  choose(gpu, order)        the first runtime that sees the GPU, installing as needed
"""
import hashlib
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import urllib.request
import zipfile

import paths
import osproc

BUILD = "b10777-e3de715"
TAG = "prism-" + BUILD
BASE = f"https://github.com/PrismML-Eng/llama.cpp/releases/download/{TAG}/"
# (file, bytes, sha256) per backend, in unpack order
ASSETS = {
    "cuda": [(f"llama-prism-{BUILD}-bin-win-cuda-12.4-x64.zip", 313951324,
              "fa5874a1412e251a6efb13f289e97bacbbb4e7fc6714c1836b4fc6c1dc863462"),
             ("cudart-llama-bin-win-cuda-12.4-x64.zip", 391443627,
              "8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6")],
    "hip": [(f"llama-prism-{BUILD}-bin-win-hip-radeon-x64.zip", 342522145,
             "371921702ccc41ff235836ea78e575b0a054fbfaf4711d1976a79577e982d846")],
    "vulkan": [(f"llama-prism-{BUILD}-bin-win-vulkan-x64.zip", 31298865,
                "6bf30d60dd35ae1129ae221593d79bed053c775c6ce8554f75cfe171f3028f10")],
    "sycl": [(f"llama-prism-{BUILD}-bin-win-cpu-x64.zip", 19530958,
              "cff7eeff19163e6263720618cf98023715b8dac14d0873f5be0918765de323c4"),
             (f"llama-prism-{BUILD}-bin-win-sycl-x64.zip", 103156751,
              "96b99f18a9ad70c5d50feb4d07b7d4cabf901ad6364e22710b837e848c1183bd")],
    "cpu": [(f"llama-prism-{BUILD}-bin-win-cpu-x64.zip", 19530958,
             "cff7eeff19163e6263720618cf98023715b8dac14d0873f5be0918765de323c4")],
}
if not osproc.WINDOWS:
    # Linux: PrismML's own Ubuntu builds of the same release. Its CUDA build needs NVIDIA's runtime and BLAS libraries,
    # which it doesn't carry (the Windows release has them as a separate zip): NVIDIA's packages on PyPI are the same
    # files. CUDA 12.4 needs driver 550 or newer. HIP needs AMD's ROCm 7 installed; without it Vulkan is used.
    _L = f"llama-prism-{BUILD}-bin-"
    _PYPI = "https://files.pythonhosted.org/packages/"
    if platform.machine().lower() in ("aarch64", "arm64"):
        ASSETS = {
            "vulkan": [(_L + "ubuntu-vulkan-arm64.tar.gz", 28369514,
                        "5df90f4c5009285b0b45a4760967be83e3da6206b6bb119fc9db1d1c4ad66d1d")],
            "cpu": [(_L + "ubuntu-arm64.tar.gz", 13882762,
                     "48a38627651fea3e4e93e8ef114d056b53f26da7549da0db01c63df7cc09a09c")]}
    else:
        ASSETS = {
            "cuda": [(_L + "linux-cuda-12.4-x64.tar.gz", 326799565,
                      "380eaf66b2140e8022532626041e7bd71600eb4fa434edca1d499b7fc878d46e"),
                     (_PYPI + "ea/27/1795d86fe88ef397885f2e580ac37628ed058a92ed2c39dc8eac3adf0619/"
                      "nvidia_cuda_runtime_cu12-12.4.127-py3-none-manylinux2014_x86_64.whl", 883737,
                      "64403288fa2136ee8e467cdc9c9427e0434110899d07c779f25b5c068934faa5"),
                     (_PYPI + "ae/71/1c91302526c45ab494c23f61c7a84aa568b8c1f9d196efa5993957faf906/"
                      "nvidia_cublas_cu12-12.4.5.8-py3-none-manylinux2014_x86_64.whl", 363438805,
                      "2fc8da60df463fdefa81e323eef2e36489e1c94335b5358bcb38360adf75ac9b")],
            "hip": [(_L + "ubuntu-rocm-7.2-x64.tar.gz", 155948256,
                     "228d484650073036bab3cedfe57374d6ad4237c86562c5f5ee7c638b654caf35")],
            "vulkan": [(_L + "ubuntu-vulkan-x64.tar.gz", 35937247,
                        "b53d24c9fcf704656045fa62d2d1500d290da49800aa6ec0066f05f3367af498")],
            "sycl": [(_L + "ubuntu-sycl-fp16-x64.tar.gz", 45150765,
                      "5d3c78c2965b1f623abaabccf26743e8edde200d68d810bc2b89c40c7b4bcbb0")],
            "cpu": [(_L + "ubuntu-x64.tar.gz", 17882710,
                     "3f97b6fbec0065fede2be92f05df531c1050636fc2613e1ba0d975249df19713")]}
DEVICE_PREFIX = {"cuda": "CUDA", "hip": "ROCm", "vulkan": "Vulkan", "sycl": "SYCL", "cpu": ""}
_lock = threading.Lock()


def runtime_dir(backend):
    return paths.data("runtimes", f"{backend}-{TAG}")


def server_exe(folder):
    """llama-server.exe in a runtime folder (the zips unpack flat or into one subfolder)."""
    for base, _dirs, files in os.walk(folder):
        if osproc.LLAMA_SERVER in files:
            return os.path.join(base, osproc.LLAMA_SERVER)
    return ""


def installed(backend):
    return bool(os.path.isfile(os.path.join(runtime_dir(backend), ".ok")) and server_exe(runtime_dir(backend)))


def exe_dir(backend):
    return os.path.dirname(server_exe(runtime_dir(backend)))


def download_mib(backend):
    return sum(size for _f, size, _h in ASSETS.get(backend, [])) // 1048576


def _fetch(url, dest, size, sha, progress, done_before, total):
    h = hashlib.sha256()
    got = 0
    req = urllib.request.Request(url, headers={"User-Agent": "Zazen"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            progress(done_before + got, total)
    if got != size or h.hexdigest() != sha:
        raise RuntimeError(f"{os.path.basename(dest)} did not match its published checksum (got {got:,} bytes): the "
                           f"download was damaged or changed. Try again.")


def _unpack(archive, dest):
    """Unpack a release archive into dest; never outside it. A .whl (NVIDIA's libraries): only its .so files, which
    _finish puts beside the server."""
    if archive.endswith(".tar.gz"):
        with tarfile.open(archive) as tf:
            tf.extractall(dest, filter="data")          # refuses absolute paths, "..", and links leaving dest
        return
    with zipfile.ZipFile(archive) as zf:
        names = []
        for m in zf.infolist():
            target = os.path.realpath(os.path.join(dest, m.filename))
            if not target.startswith(os.path.realpath(dest) + os.sep) and target != os.path.realpath(dest):
                raise RuntimeError(f"{os.path.basename(archive)} has an entry outside its folder: {m.filename}")
            if not archive.endswith(".whl") or re.search(r"\.so(\.\d+)*$", m.filename):
                names.append(m)
        zf.extractall(dest, names)


def _finish(backend, dest, exe):
    """The CUDA libraries go beside the server, where it looks for them."""
    if backend != "cuda":
        return
    home = os.path.dirname(exe)
    if osproc.WINDOWS:                               # the CUDA DLLs unpack beside the zip root
        for f in os.listdir(dest):
            if f.lower().endswith(".dll") and not os.path.exists(os.path.join(home, f)):
                shutil.copy2(os.path.join(dest, f), home)
        return
    nv = os.path.join(dest, "nvidia")
    for base, _dirs, files in os.walk(nv):
        for f in files:
            shutil.move(os.path.join(base, f), os.path.join(home, f))
    shutil.rmtree(nv, ignore_errors=True)


def install(backend, progress=lambda done, total: None):
    """Download and unpack a runtime. Safe to call again: an installed runtime returns at once."""
    if backend not in ASSETS:
        raise ValueError(f"unknown runtime '{backend}' (one of {', '.join(ASSETS)})")
    with _lock:
        if installed(backend):
            return exe_dir(backend)
        dest = runtime_dir(backend)
        shutil.rmtree(dest, ignore_errors=True)
        os.makedirs(dest, exist_ok=True)
        total = sum(s for _f, s, _h in ASSETS[backend])
        done = 0
        tmp = tempfile.mkdtemp(prefix="zazen-rt-")
        try:
            for name, size, sha in ASSETS[backend]:
                z = os.path.join(tmp, name.rsplit("/", 1)[-1])
                _fetch(name if name.startswith("https://") else BASE + name, z, size, sha, progress, done, total)
                done += size
                _unpack(z, dest)
                os.remove(z)
            exe = server_exe(dest)
            if not exe:
                raise RuntimeError(f"the {backend} runtime unpacked without {osproc.LLAMA_SERVER}")
            _finish(backend, dest, exe)
            with open(os.path.join(dest, ".ok"), "w") as f:
                f.write(TAG)
            return os.path.dirname(exe)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


_DEV_RX = re.compile(r"^\s*([A-Za-z]+)(\d+):\s*(.+?)\s*\((\d+)\s*MiB,\s*(\d+)\s*MiB free\)", re.M)


def parse_devices(text):
    return [{"id": f"{m.group(1)}{m.group(2)}", "name": m.group(3), "total_mib": int(m.group(4)),
             "free_mib": int(m.group(5))} for m in _DEV_RX.finditer(text or "")]


_dev_cache = {}


def _env(folder):
    import llama_local
    return llama_local._server_env(folder)


def devices(folder, refresh=False):
    """GPUs a runtime folder's llama-server can use ([] = none, or it failed to load its backend). Cached per folder
    for the app's lifetime (starting the backend to list devices takes a second or two)."""
    exe = server_exe(folder) if folder and os.path.isdir(folder) else ""
    if not exe:
        return []
    if not refresh and exe in _dev_cache:
        return [dict(d) for d in _dev_cache[exe]]
    try:
        out = subprocess.run([exe, "--list-devices"], capture_output=True, text=True, timeout=60,
                             cwd=os.path.dirname(exe), env=_env(os.path.dirname(exe)), creationflags=osproc.NO_WINDOW)
    except Exception:
        return []
    found = parse_devices((out.stdout or "") + "\n" + (out.stderr or ""))
    _dev_cache[exe] = found
    return [dict(d) for d in found]


def pick_device(devs, gpu):
    """The listed device that is `gpu` (by name, else the most memory): with Vulkan or HIP a laptop's integrated GPU
    is listed too, and llama.cpp would split the model across both."""
    if not devs:
        return None
    name = str((gpu or {}).get("name") or "").lower()
    by_name = [d for d in devs if name and (name in d["name"].lower() or d["name"].lower() in name)]
    if by_name:
        return max(by_name, key=lambda d: d["total_mib"])
    # no name match: the same vendor, never by size alone. Vulkan lists a laptop's integrated Radeon with the shared
    # system RAM as its memory (8,143 MiB on the RTX 3070 laptop, more than the 3070's own 8,017)
    words = {"nvidia": ("nvidia", "geforce", "rtx", "quadro"), "amd": ("radeon rx", "radeon pro", "amd radeon rx"),
             "intel": ("arc",)}.get(str((gpu or {}).get("vendor") or ""), ())
    by_vendor = [d for d in devs if any(w in d["name"].lower() for w in words)]
    return max(by_vendor, key=lambda d: d["total_mib"]) if by_vendor else (devs[0] if len(devs) == 1 else None)


def choose(gpu, order, progress=lambda backend, done, total: None, install_missing=True, existing=None):
    """The first runtime in `order` that sees this GPU. existing: {backend: folder} of builds already set up outside
    the app's runtimes folder (a profile's own llama_dir), used instead of downloading that backend.
    -> (backend, exe_dir, device or None, notes)."""
    notes = []
    for backend, folder in (existing or {}).items():
        if backend in order[:1] and folder and os.path.isfile(os.path.join(folder, osproc.LLAMA_SERVER)):
            dev = pick_device(devices(folder), gpu)
            if dev:
                return backend, folder, dev, notes
    for backend in order:
        if backend not in ASSETS:
            notes.append(f"{backend}: no build for this system")
            continue
        if backend == "cpu":
            if install_missing or installed("cpu"):
                return "cpu", install("cpu", lambda d, t: progress("cpu", d, t)), None, notes
            continue
        if not installed(backend):
            if not install_missing:
                continue
            try:
                install(backend, lambda d, t, b=backend: progress(b, d, t))
            except Exception as e:
                notes.append(f"{backend}: could not install ({str(e)[:160]})")
                continue
        devs = devices(runtime_dir(backend))
        dev = pick_device(devs, gpu)
        if dev and dev["total_mib"] >= 2048:
            return backend, exe_dir(backend), dev, notes
        notes.append(f"{backend}: the runtime does not see {(gpu or {}).get('name', 'the GPU')}"
                     + (f" (it lists {', '.join(d['name'] for d in devs)})" if devs else
                        " (no GPU listed: driver missing or too old for it)"))
    return None, "", None, notes
