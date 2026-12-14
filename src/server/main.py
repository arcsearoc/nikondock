"""NikonDock — 尼康相机照片导入飞牛 fnOS NAS。

三种导入通道:
  1. USB/MTP   — 相机 USB 线连到 NAS, 通过 libmtp/gphoto2 读取相机存储
  2. SD 卡读卡器 — 相机卡插在读卡器上连到 NAS, 直接读取挂载点 (最稳)
  3. Web 上传  — 手机/电脑浏览器打开页面上传

统一入库逻辑: 按 EXIF 拍摄时间整理到 {目标目录}/{YYYY}/{MM}/{文件名},
支持 RAW(NEF/NRW) + JPEG + 视频, 重名自动加序号, 可选去重(拍摄时间+大小)。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------

DATA_SHARE_PATHS = [
    p for p in os.environ.get("TRIM_DATA_SHARE_PATHS", "").split(":") if p
]

PHOTO_EXTS = {
    ".nef", ".nrw", ".jpg", ".jpeg", ".tif", ".tiff",
    ".rw2", ".arw", ".orf", ".raf", ".dng", ".heif", ".nif", ".png",
}
VIDEO_EXTS = {".mov", ".mp4"}
MEDIA_EXTS = PHOTO_EXTS | VIDEO_EXTS
IMAGE_EXTENSIONS = sorted(PHOTO_EXTS | VIDEO_EXTS)

MTP_MOUNT_ROOT = Path("/mnt/mtp")

# 数据根：默认 /var/lib/nikondock；fnOS 上由 compose 映射 TRIM_PKGVAR 进来。
# NIKONDOCK_DATA_DIR 可显式覆盖（本地开发用）。
DATA_ROOT = Path(os.environ.get("NIKONDOCK_DATA_DIR", "/var/lib/nikondock"))
PKGVAR = DATA_ROOT
# 额外扫描的挂载根（冒号分隔）：开发/测试时把照片目录放进来即可模拟读卡器。
EXTRA_SCAN_ROOTS = [
    Path(p) for p in os.environ.get("NIKONDOCK_SCAN_ROOTS", "").split(":") if p
]
STATIC_DIR = Path(os.environ.get("NIKONDOCK_STATIC") or str(Path(__file__).resolve().parent.parent / "static"))
SHARE_DIR = Path(os.environ.get("NIKONDOCK_SHARE") or (
    DATA_SHARE_PATHS[0] if DATA_SHARE_PATHS else str(STATIC_DIR.parent / "share")
))
LIBRARY_DIR = Path(os.environ.get("NIKONDOCK_LIBRARY") or (
    "/data/library" if Path("/data/library").exists() else str(SHARE_DIR)
))
STAGING_DIR = PKGVAR / "staging"          # 导入中转(缩略图等)
DB_FILE = PKGVAR / "nikondock.json"        # 导入记录 + 去重索引

log = logging.getLogger("nikondock")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

# --------------------------------------------------------------------------
# 持久化: 导入记录 + 去重索引
# --------------------------------------------------------------------------


@dataclass
class Job:
    id: str
    kind: str                     # "mtp" | "mount" | "upload"
    source: str
    dest: str
    status: str = "pending"       # pending|running|done|error|canceled
    created: float = field(default_factory=time.time)
    finished: Optional[float] = None
    total: int = 0
    imported: int = 0
    skipped: int = 0
    failed: int = 0
    bytes: int = 0
    message: str = ""
    items: list = field(default_factory=list)


class Store:
    """nikondock.json: {"jobs": [...], "seen": {key: [dest,...]}}"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.jobs: dict[str, Job] = {}
        self.seen: dict[str, list] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            log.warning("store load failed: %s", exc)
            return
        for raw in data.get("jobs", []):
            try:
                job = Job(**raw)
                self.jobs[job.id] = job
            except TypeError:
                known = set(Job.__dataclass_fields__)
                job = Job(**{k: v for k, v in raw.items() if k in known})
                self.jobs[job.id] = job
        self.seen = data.get("seen", {})

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "jobs": [j.__dict__ for j in sorted(
                self.jobs.values(), key=lambda x: x.created, reverse=True)[:200]],
            "seen": self.seen,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def add_job(self, job: Job) -> None:
        self.jobs[job.id] = job
        self._save()

    def update_job(self, job: Job) -> None:
        self.jobs[job.id] = job
        self._save()

    def record_import(self, key: str, dest: str) -> None:
        self.seen.setdefault(key, [])
        if dest not in self.seen[key]:
            self.seen[key].append(dest)

    def lookup(self, key: str) -> Optional[str]:
        hits = self.seen.get(key)
        return hits[-1] if hits else None


STORE = Store(DB_FILE)

# --------------------------------------------------------------------------
# 文件名与 EXIF
# --------------------------------------------------------------------------


def sanitize_filename(name: str) -> str:
    name = os.path.basename(name).strip() or "IMG_0000"
    name = name.replace("/", "_").replace("\x00", "")
    if not Path(name).suffix:
        name += ".jpg"
    return name[:120]


def exif_datetime(path: Path) -> Optional[datetime]:
    """用 exiftool 读拍摄时间; 失败回退文件系统 mtime。"""
    try:
        out = subprocess.run(
            ["exiftool", "-s3", "-DateTimeOriginal", "-CreateDate",
             "-FileModifyDate", str(path)],
            capture_output=True, text=True, timeout=20,
        )
        if out.returncode == 0:
            for line in out.stdout.splitlines():
                m = re.search(
                    r"(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})", line)
                if m:
                    try:
                        return datetime(*map(int, m.groups()))
                    except ValueError:
                        continue
    except Exception:  # noqa: BLE001
        pass
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return None


def dest_dir_for(dt: Optional[datetime], fallback: Optional[datetime] = None) -> Path:
    dt = dt or fallback or datetime.now()
    return LIBRARY_DIR / f"{dt.year:04d}" / f"{dt.month:02d}"


def unique_dest(dest_dir: Path, filename: str) -> Path:
    dest = dest_dir / filename
    if not dest.exists():
        return dest
    stem, suffix = os.path.splitext(filename)
    for i in range(1, 1000):
        cand = dest_dir / f"{stem}_{i:02d}{suffix}"
        if not cand.exists():
            return cand
    return dest_dir / f"{stem}_{uuid.uuid4().hex[:6]}{suffix}"


def is_media(name: str) -> bool:
    return Path(name).suffix.lower() in MEDIA_EXTS


def thumb_for(path: Path, job_id: str) -> Optional[str]:
    """为 JPEG/HEIF 生成缩略图到 staging/thumbs/。

    用 stdout 重定向而不是 -w：-w 的相对路径在只读/特殊文件系统上会写偏。
    """
    if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".heif", ".nif"}:
        return None
    thumb_dir = STAGING_DIR / "thumbs"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    out = thumb_dir / (path.stem + "-" + job_id[:6] + ".jpg")
    try:
        with out.open("wb") as fh:
            proc = subprocess.run(
                ["exiftool", "-b", "-ThumbnailImage", "-ThumbnailImage",
                 str(path)],
                stdout=fh, stderr=subprocess.DEVNULL, timeout=30,
            )
        if proc.returncode == 0 and out.stat().st_size > 200:
            return f"/api/thumbs/{out.name}"
        out.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return None


# --------------------------------------------------------------------------
# 导入核心
# --------------------------------------------------------------------------


async def iter_source_files(src: Path) -> list:
    """递归列出源目录里的照片/视频(排除隐藏文件)。"""
    files: list = []
    for root, dirs, names in os.walk(src):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for n in names:
            if n.startswith(".") or not is_media(n):
                continue
            files.append(Path(root) / n)
    files.sort(key=lambda p: (p.stat().st_mtime if p.exists() else 0, str(p)))
    return files


def _copy_file(src: Path, dest: Path) -> None:
    shutil.copy2(str(src), str(dest))
    try:
        src.unlink()
    except OSError:
        pass  # 源在只读挂载上（MTP/读卡器只读直通），保留源文件


async def move_file(src: Path, dest: Path) -> None:
    """移动文件到库；源只读时退化为复制（保留源）。"""
    def do_move():
        try:
            shutil.move(str(src), str(dest))
        except OSError:
            _copy_file(src, dest)
    await asyncio.to_thread(do_move)


async def import_one(src: Path, job: Job, dedupe: bool) -> dict:
    """导入单个文件到库, 返回 item 记录。"""
    name = sanitize_filename(src.name)
    dt = await asyncio.to_thread(exif_datetime, src)
    dest_dir = await asyncio.to_thread(dest_dir_for, dt, src)
    size = src.stat().st_size if src.exists() else 0

    key = f"{dt.isoformat()}|{size}" if dt else None
    if dedupe and key:
        prev = STORE.lookup(key)
        if prev:
            return {"name": name, "skipped": True,
                    "reason": "已导入过（拍摄时间+大小一致）",
                    "dest": prev, "shotAt": dt.isoformat() if dt else None}

    dest = await asyncio.to_thread(unique_dest, dest_dir, name)
    dest_dir.mkdir(parents=True, exist_ok=True)

    if src.exists():
        await move_file(src, dest)
    else:
        return {"name": name, "skipped": True, "reason": "源文件已不在",
                "dest": str(dest), "shotAt": dt.isoformat() if dt else None}

    if dedupe and key:
        STORE.record_import(key, str(dest))

    thumb = await asyncio.to_thread(thumb_for, dest, job.id)
    job.bytes += size
    return {"name": name, "skipped": False, "dest": str(dest),
            "shotAt": dt.isoformat() if dt else None, "size": size, "thumb": thumb}


async def run_import_job(job: Job, files: list, dedupe: bool) -> None:
    job.status = "running"
    job.total = len(files)
    STORE.update_job(job)
    for i, src in enumerate(files, 1):
        if job.status == "canceled":
            break
        try:
            item = await import_one(src, job, dedupe)
            if item.get("skipped"):
                job.skipped += 1
            else:
                job.imported += 1
            job.items.append(item)
        except Exception as exc:  # noqa: BLE001
            log.exception("import failed: %s", src)
            job.failed += 1
            job.items.append({"name": src.name, "skipped": True,
                              "reason": f"导入失败: {exc}"})
        if i % 5 == 0 or i == len(files):
            STORE.update_job(job)
    job.status = "canceled" if job.status == "canceled" else "done"
    job.finished = time.time()
    if job.failed:
        job.message = f"{job.imported} 导入 / {job.skipped} 跳过 / {job.failed} 失败"
    else:
        job.message = f"{job.imported} 导入 / {job.skipped} 跳过"
    STORE.update_job(job)


# --------------------------------------------------------------------------
# MTP / 挂载点探测
# --------------------------------------------------------------------------


def list_mount_points() -> list:
    """候选照片源: /mnt/mtp/*(MTP 相机) + 可移动挂载点。"""
    out: list = []
    candidates: list = []
    for root in (MTP_MOUNT_ROOT, Path("/media"), Path("/run/media"),
                 Path("/run/user/0/gvfs"), Path("/mnt"), Path("/mnt/host"),
                 *EXTRA_SCAN_ROOTS):
        if root.is_dir():
            try:
                candidates.extend(sorted(root.iterdir()))
            except PermissionError:
                continue
    seen_names: set = set()
    for cand in candidates:
        if not cand.is_dir() or cand.name.startswith("."):
            continue
        name = str(cand)
        if name in seen_names:
            continue
        has_dcim = (cand / "DCIM").is_dir()
        media_count = 0
        try:
            for p in cand.rglob("*"):
                if p.is_file() and is_media(p.name):
                    media_count += 1
                    if media_count > 99:
                        break
        except PermissionError:
            continue
        if not has_dcim and media_count == 0:
            continue
        seen_names.add(name)
        out.append({
            "path": name,
            "label": cand.name,
            "kind": "mtp" if cand.parent == MTP_MOUNT_ROOT else "mount",
            "mediaCount": media_count,
            "hasDCIM": has_dcim,
        })
    return out


def scan_source(src: Path) -> list:
    """预览源目录中的媒体文件。"""
    files = sorted(
        (p for p in src.rglob("*") if p.is_file() and is_media(p.name)
         and not p.name.startswith(".")),
        key=lambda p: str(p),
    )
    return [{"path": str(p.relative_to(src)), "name": p.name,
             "size": p.stat().st_size if p.exists() else 0}
            for p in files[:2000]]


# --------------------------------------------------------------------------
# FastAPI
# --------------------------------------------------------------------------

app = FastAPI(title="NikonDock", docs_url=None, redoc_url=None)


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "library": str(LIBRARY_DIR), "share": str(SHARE_DIR),
            "dedupeDefault": os.environ.get("NIKONDOCK_DEDUPE", "true") == "true"}


@app.get("/api/settings")
async def settings() -> dict:
    return {
        "library": str(LIBRARY_DIR),
        "share": str(SHARE_DIR),
        "dedupe": os.environ.get("NIKONDOCK_DEDUPE", "true") == "true",
        "exiftool": shutil.which("exiftool") is not None,
        "gphoto2": shutil.which("gphoto2") is not None,
        "sources": list_mount_points(),
        "extensions": IMAGE_EXTENSIONS,
    }


@app.get("/api/sources/scan")
async def sources_scan(source: str) -> dict:
    src = Path(source)
    if not src.is_dir():
        raise HTTPException(400, "源目录不存在")
    return {"source": str(src), "files": scan_source(src)}


@app.get("/api/library/stats")
async def library_stats() -> dict:
    """按年月统计库内文件数。"""
    if not LIBRARY_DIR.is_dir():
        return {"total": 0, "years": []}
    years: list = []
    total = 0
    for year_dir in sorted(LIBRARY_DIR.iterdir()):
        if not year_dir.is_dir() or not year_dir.name.isdigit():
            continue
        months: list = []
        for month_dir in sorted(year_dir.iterdir()):
            if not month_dir.is_dir() or not month_dir.name.isdigit():
                continue
            count = sum(1 for p in month_dir.rglob("*") if p.is_file()
                        and is_media(p.name))
            months.append({"month": month_dir.name, "count": count})
            total += count
        years.append({"year": year_dir.name,
                      "count": sum(m["count"] for m in months), "months": months})
    return {"total": total, "years": years}


@app.get("/api/library/tree")
async def library_tree(year: Optional[str] = None, month: Optional[str] = None) -> dict:
    """浏览库内文件。"""
    root = LIBRARY_DIR
    if year:
        root = root / year
        if month:
            root = root / month
    if not root.is_dir():
        raise HTTPException(404, "目录不存在")
    items: list = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or not is_media(p.name):
            continue
        st = p.stat()
        items.append({
            "name": p.name,
            "path": str(p.relative_to(LIBRARY_DIR)),
            "size": st.st_size,
            "mtime": st.st_mtime,
            "isImage": p.suffix.lower() in PHOTO_EXTS,
        })
    return {"dir": str(root), "items": items[:3000]}


@app.get("/api/library/file")
async def library_file(path: str) -> FileResponse:
    lib = LIBRARY_DIR.resolve()
    target = (lib / path).resolve()
    if not str(target).startswith(str(lib)):
        raise HTTPException(403, "路径越界")
    if not target.is_file():
        raise HTTPException(404, "文件不存在")
    return FileResponse(target, filename=target.name)


# ---- 导入任务 -------------------------------------------------------------


@app.get("/api/jobs")
async def list_jobs() -> dict:
    jobs = sorted(STORE.jobs.values(), key=lambda j: j.created, reverse=True)
    return {"jobs": [j.__dict__ for j in jobs[:100]]}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str) -> dict:
    job = STORE.jobs.get(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    return job.__dict__


@app.post("/api/jobs/import")
async def start_import(request: Request) -> dict:
    """从已探测的源导入照片。

    body: {"source": "/mnt/mtp/Nikon", "kind": "mtp|mount",
           "dest": 可选覆盖库目录, "dedupe": bool, "files": [相对路径|全部]}
    """
    body = await request.json()
    source_raw = str(body.get("source", ""))
    if not source_raw or ".." in source_raw.split("/"):
        raise HTTPException(400, "source 非法")
    source = Path(source_raw)
    if not source.is_dir():
        raise HTTPException(400, f"源目录不存在: {source}")

    kind = "mtp" if source.parent == MTP_MOUNT_ROOT or source == Path("/mnt/host") else str(body.get("kind", "mount"))
    dest_override = body.get("dest")
    dedupe = bool(body.get("dedupe",
                            os.environ.get("NIKONDOCK_DEDUPE", "true") == "true"))
    picked = body.get("files") or None

    job = Job(id=uuid.uuid4().hex[:12], kind=kind, source=str(source),
              dest=str(dest_override or LIBRARY_DIR))
    STORE.add_job(job)

    if picked:
        source_resolved = source.resolve()
        files = []
        for rel in picked:
            f = (source / rel).resolve()
            if str(f).startswith(str(source_resolved)) and f.is_file():
                files.append(f)
    else:
        files = await iter_source_files(source)

    async def worker():
        try:
            await run_import_job(job, files, dedupe)
        except Exception:  # noqa: BLE001
            log.exception("job %s crashed", job.id)
            job.status = "error"
            job.message = "任务异常终止"
            STORE.update_job(job)

    asyncio.create_task(worker())
    return job.__dict__


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str) -> dict:
    job = STORE.jobs.get(job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    job.status = "canceled"
    STORE.update_job(job)
    return job.__dict__


@app.post("/api/upload")
async def upload(request: Request) -> dict:
    """Web 上传: multipart, 字段 files[]; 按 EXIF 时间自动归档。"""
    form = await request.form()
    upload_dir = STAGING_DIR / ("upload-" + uuid.uuid4().hex[:8])
    upload_dir.mkdir(parents=True, exist_ok=True)
    job = Job(id=uuid.uuid4().hex[:12], kind="upload", source="web-upload",
              dest=str(LIBRARY_DIR))
    STORE.add_job(job)

    saved: list = []
    for key in form:
        up: UploadFile = form[key]  # type: ignore[assignment]
        if not is_media(up.filename or ""):
            continue
        dest = upload_dir / sanitize_filename(up.filename or "upload.bin")
        counter = 1
        while dest.exists():
            stem, suffix = os.path.splitext(dest.name)
            dest = upload_dir / f"{stem}_{counter}{suffix}"
            counter += 1
        size = 0
        with dest.open("wb") as fh:
            while chunk := await up.read(1 << 20):
                fh.write(chunk)
                size += len(chunk)
        if size == 0:
            dest.unlink(missing_ok=True)
            continue
        saved.append(dest)

    job.source = f"web-upload ({len(saved)} 个文件)"
    STORE.update_job(job)

    async def worker():
        try:
            await run_import_job(job, saved, dedupe=True)
            shutil.rmtree(upload_dir, ignore_errors=True)
        except Exception:  # noqa: BLE001
            log.exception("upload job %s crashed", job.id)
            job.status = "error"
            STORE.update_job(job)

    asyncio.create_task(worker())
    return job.__dict__


@app.get("/api/thumbs/{name}")
async def thumb(name: str) -> FileResponse:
    base = (STAGING_DIR / "thumbs").resolve()
    target = (base / name).resolve()
    if not str(target).startswith(str(base)) or not target.is_file():
        raise HTTPException(404, "缩略图不存在")
    return FileResponse(target)


# ---- 前端 ------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"),
                        media_type="text/html")


if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def main() -> None:
    import uvicorn
    uvicorn.run(app, host="0.0.0.0",
                port=int(os.environ.get("NIKONDOCK_PORT", "8080")),
                log_level="info")


if __name__ == "__main__":
    main()