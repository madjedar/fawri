"""Zero-cost offline media, PDF, archive, and duplicate-file tools using already-installed libraries + local ffmpeg."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from pypdf import PdfReader, PdfWriter

from local_agent.tools import ToolRegistry, ToolResult

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    wg = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if wg.exists():
        for exe in wg.rglob("ffmpeg.exe"):
            return str(exe)
    return None


class ImageConvertArgs(BaseModel):
    input_path: str = Field(description="Path to source image.")
    output_path: str | None = Field(default=None, description="Optional destination path.")
    output_format: str | None = Field(default=None, description="Target format: png, jpg, webp, bmp, ico, pdf.")
    width: int | None = Field(default=None, ge=16, le=8000)
    height: int | None = Field(default=None, ge=16, le=8000)
    max_size: int | None = Field(default=None, ge=16, le=8000, description="Max dimension keeping aspect ratio.")
    quality: int = Field(default=85, ge=10, le=100)
    grayscale: bool = False
    rotate_deg: int = Field(default=0, description="Rotate counter-clockwise degrees (e.g. 90, 180, 270).")


class PdfUtilityArgs(BaseModel):
    action: Literal["merge", "split", "extract_pages", "info"] = Field(description="PDF utility action.")
    inputs: list[str] = Field(min_length=1, description="One or more PDF file paths.")
    output_path: str | None = Field(default=None, description="Output PDF file path or output folder for split.")
    pages: str | None = Field(default=None, description="1-indexed page selection like '1-3,5' for extract_pages.")


class ArchiveArgs(BaseModel):
    action: Literal["compress", "extract", "list"] = Field(description="Archive action.")
    source: str = Field(description="Folder/file to compress, or archive (.zip/.tar.gz) to extract/list.")
    destination: str | None = Field(default=None, description="Output zip path or target extraction folder.")


class MediaFfmpegArgs(BaseModel):
    action: Literal["extract_audio", "compress_video", "convert", "trim", "info"] = Field(description="Offline ffmpeg action.")
    input_path: str = Field(description="Input audio/video file path.")
    output_path: str | None = Field(default=None, description="Optional output file path.")
    start_sec: float | None = Field(default=None, ge=0.0)
    end_sec: float | None = Field(default=None, ge=0.0)
    target_format: str | None = Field(default=None, description="Output extension e.g. mp3, wav, mp4, gif.")


class HashDupArgs(BaseModel):
    action: Literal["hash_file", "find_duplicates"] = Field(description="hash_file or find_duplicates in a folder.")
    path: str = Field(description="File path (for hash_file) or directory path (for find_duplicates).")
    algorithm: Literal["sha256", "md5"] = "sha256"
    max_files: int = Field(default=1000, ge=10, le=10000)


def _handle_image_convert(args: ImageConvertArgs) -> ToolResult:
    src = Path(args.input_path).expanduser().resolve()
    if not src.exists():
        return ToolResult(ok=False, summary=f"الصورة غير موجودة: {src}", error="File not found")

    fmt = (args.output_format or (Path(args.output_path).suffix.lstrip(".") if args.output_path else "") or src.suffix.lstrip(".")).lower()
    if fmt == "jpeg":
        fmt = "jpg"
    dest = Path(args.output_path).expanduser().resolve() if args.output_path else src.with_name(f"{src.stem}_edited.{fmt}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src) as img:
        img = ImageOps.exif_transpose(img)
        if args.rotate_deg:
            img = img.rotate(args.rotate_deg, expand=True)
        if args.max_size:
            img.thumbnail((args.max_size, args.max_size), Image.Resampling.LANCZOS)
        elif args.width or args.height:
            w = args.width or img.width
            h = args.height or img.height
            img = img.resize((w, h), Image.Resampling.LANCZOS)
        if args.grayscale:
            img = img.convert("L")
        if fmt in {"jpg", "pdf"} and img.mode in {"RGBA", "P", "LA"}:
            img = img.convert("RGB")
        pil_fmt = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "bmp": "BMP", "ico": "ICO", "pdf": "PDF"}.get(fmt, fmt.upper())
        save_kwargs: dict[str, Any] = {}
        if pil_fmt in {"JPEG", "WEBP"}:
            save_kwargs["quality"] = args.quality
        img.save(dest, format=pil_fmt, **save_kwargs)
        w_out, h_out = img.size

    return ToolResult(
        ok=True,
        summary=f"تم حفظ الصورة المحوّلة ({w_out}×{h_out}): {dest}",
        data={"path": str(dest), "width": w_out, "height": h_out, "format": fmt},
    )


def _parse_page_spec(spec: str, total_pages: int) -> list[int]:
    pages: list[int] = []
    for part in (spec or "").split(","):
        p = part.strip()
        if not p:
            continue
        if "-" in p:
            a_s, b_s = p.split("-", 1)
            a, b = max(1, int(a_s)), min(total_pages, int(b_s))
            pages.extend(range(a - 1, b))
        else:
            idx = int(p) - 1
            if 0 <= idx < total_pages:
                pages.append(idx)
    return pages


def _handle_pdf_utility(args: PdfUtilityArgs) -> ToolResult:
    paths = [Path(p).expanduser().resolve() for p in args.inputs]
    for p in paths:
        if not p.exists():
            return ToolResult(ok=False, summary=f"ملف PDF غير موجود: {p}", error="File not found")

    if args.action == "info":
        r = PdfReader(str(paths[0]))
        return ToolResult(
            ok=True,
            summary=f"ملف PDF يحتوي على {len(r.pages)} صفحة.",
            data={"path": str(paths[0]), "pages": len(r.pages), "title": (r.metadata.title if r.metadata else None)},
        )

    if args.action == "merge":
        if len(paths) < 2:
            return ToolResult(ok=False, summary="الدمج يحتاج ملفّي PDF على الأقل.", error="Need >= 2 PDFs")
        dest = Path(args.output_path).expanduser().resolve() if args.output_path else paths[0].with_name(f"{paths[0].stem}_merged.pdf")
        writer = PdfWriter()
        total = 0
        for p in paths:
            r = PdfReader(str(p))
            for pg in r.pages:
                writer.add_page(pg)
                total += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as fh:
            writer.write(fh)
        return ToolResult(ok=True, summary=f"تم دمج {len(paths)} ملفات ({total} صفحة): {dest}", data={"path": str(dest), "pages": total})

    src = paths[0]
    reader = PdfReader(str(src))
    if args.action == "split":
        out_dir = Path(args.output_path).expanduser().resolve() if args.output_path else src.with_name(f"{src.stem}_pages")
        out_dir.mkdir(parents=True, exist_ok=True)
        created = []
        for idx, page in enumerate(reader.pages, start=1):
            w = PdfWriter()
            w.add_page(page)
            out_file = out_dir / f"{src.stem}_p{idx:03d}.pdf"
            with out_file.open("wb") as fh:
                w.write(fh)
            created.append(str(out_file))
        return ToolResult(ok=True, summary=f"تم تقسيم PDF إلى {len(created)} ملف داخل: {out_dir}", data={"output_dir": str(out_dir), "count": len(created)})

    # extract_pages
    indices = _parse_page_spec(args.pages or "1", len(reader.pages))
    if not indices:
        return ToolResult(ok=False, summary="نطاق الصفحات غير صالح.", error="Empty page selection")
    dest = Path(args.output_path).expanduser().resolve() if args.output_path else src.with_name(f"{src.stem}_extracted.pdf")
    writer = PdfWriter()
    for idx in indices:
        writer.add_page(reader.pages[idx])
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as fh:
        writer.write(fh)
    return ToolResult(ok=True, summary=f"تم استخراج {len(indices)} صفحة إلى: {dest}", data={"path": str(dest), "pages": len(indices)})


def _handle_archive(args: ArchiveArgs) -> ToolResult:
    src = Path(args.source).expanduser().resolve()
    if not src.exists():
        return ToolResult(ok=False, summary=f"المسار غير موجود: {src}", error="Not found")

    if args.action == "compress":
        dest = Path(args.destination).expanduser().resolve() if args.destination else src.with_name(f"{src.name}.zip")
        dest.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if src.is_file():
                zf.write(src, arcname=src.name)
                count = 1
            else:
                for item in src.rglob("*"):
                    if item.is_file():
                        zf.write(item, arcname=item.relative_to(src))
                        count += 1
        return ToolResult(ok=True, summary=f"تم ضغط {count} ملف في: {dest}", data={"path": str(dest), "files": count})

    if args.action == "list":
        if zipfile.is_zipfile(src):
            with zipfile.ZipFile(src, "r") as zf:
                names = zf.namelist()
            return ToolResult(ok=True, summary=f"يحتوي الأرشيف على {len(names)} عنصر.", data={"entries": names[:100]})
        if tarfile.is_tarfile(src):
            with tarfile.open(src, "r:*") as tf:
                names = tf.getnames()
            return ToolResult(ok=True, summary=f"يحتوي الأرشيف على {len(names)} عنصر.", data={"entries": names[:100]})
        return ToolResult(ok=False, summary="صيغة الأرشيف غير مدعومة (zip/tar فقط).", error="Unsupported archive")

    # extract with strict zip-slip protection
    out_dir = Path(args.destination).expanduser().resolve() if args.destination else src.with_name(src.stem)
    out_dir.mkdir(parents=True, exist_ok=True)
    base_resolved = out_dir.resolve()
    extracted = 0
    if zipfile.is_zipfile(src):
        with zipfile.ZipFile(src, "r") as zf:
            for member in zf.infolist():
                target = (base_resolved / member.filename).resolve()
                if not str(target).startswith(str(base_resolved)):
                    return ToolResult(ok=False, summary="تم إيقاف الاستخراج لاحتواء الأرشيف على مسار غير آمن.", error="Unsafe path traversal")
                zf.extract(member, base_resolved)
                extracted += 1
        return ToolResult(ok=True, summary=f"تم استخراج {extracted} عنصر إلى: {out_dir}", data={"output_dir": str(out_dir), "count": extracted})
    if tarfile.is_tarfile(src):
        with tarfile.open(src, "r:*") as tf:
            for member in tf.getmembers():
                target = (base_resolved / member.name).resolve()
                if not str(target).startswith(str(base_resolved)):
                    return ToolResult(ok=False, summary="تم إيقاف الاستخراج لاحتواء الأرشيف على مسار غير آمن.", error="Unsafe path traversal")
            tf.extractall(base_resolved)
            extracted = len(tf.getmembers())
        return ToolResult(ok=True, summary=f"تم استخراج {extracted} عنصر إلى: {out_dir}", data={"output_dir": str(out_dir), "count": extracted})
    return ToolResult(ok=False, summary="صيغة الأرشيف غير مدعومة.", error="Unsupported archive")


def _handle_media_ffmpeg(args: MediaFfmpegArgs) -> ToolResult:
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        return ToolResult(ok=False, summary="أداة ffmpeg غير مثبتة محلياً.", error="ffmpeg not found")
    src = Path(args.input_path).expanduser().resolve()
    if not src.exists():
        return ToolResult(ok=False, summary=f"الملف غير موجود: {src}", error="File not found")

    if args.action == "info":
        ffprobe = shutil.which("ffprobe") or str(Path(ffmpeg).with_name("ffprobe.exe"))
        if Path(ffprobe).exists():
            p = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration,size,bit_rate:stream=codec_name,width,height", "-of", "default=noprint_wrappers=1", str(src)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, creationflags=_NO_WINDOW,
            )
            return ToolResult(ok=p.returncode == 0, summary=f"معلومات الوسائط: {src.name}", data={"info": p.stdout.strip()[:1500]})
        return ToolResult(ok=False, summary="ffprobe غير متاح.", error="ffprobe missing")

    if args.action == "extract_audio":
        ext = (args.target_format or "mp3").lstrip(".")
        dest = Path(args.output_path).expanduser().resolve() if args.output_path else src.with_suffix(f".{ext}")
        cmd = [ffmpeg, "-y", "-i", str(src), "-vn", str(dest)]
    elif args.action == "compress_video":
        dest = Path(args.output_path).expanduser().resolve() if args.output_path else src.with_name(f"{src.stem}_compressed.mp4")
        cmd = [ffmpeg, "-y", "-i", str(src), "-vcodec", "libx264", "-crf", "28", "-preset", "fast", "-acodec", "aac", str(dest)]
    elif args.action == "trim":
        dest = Path(args.output_path).expanduser().resolve() if args.output_path else src.with_name(f"{src.stem}_trimmed{src.suffix}")
        cmd = [ffmpeg, "-y"]
        if args.start_sec is not None:
            cmd += ["-ss", str(args.start_sec)]
        cmd += ["-i", str(src)]
        if args.end_sec is not None:
            cmd += ["-to", str(args.end_sec)]
        cmd += ["-c", "copy", str(dest)]
    else:  # convert
        ext = (args.target_format or (Path(args.output_path).suffix.lstrip(".") if args.output_path else "mp4")).lstrip(".")
        dest = Path(args.output_path).expanduser().resolve() if args.output_path else src.with_name(f"{src.stem}_converted.{ext}")
        cmd = [ffmpeg, "-y", "-i", str(src), str(dest)]

    dest.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=_NO_WINDOW)
    if p.returncode != 0:
        return ToolResult(ok=False, summary="فشلت معالجة الوسائط عبر ffmpeg.", error=(p.stderr or p.stdout)[-300:])
    size_mb = round(dest.stat().st_size / (1024 * 1024), 2) if dest.exists() else 0.0
    return ToolResult(ok=True, summary=f"تمت المعالجة ({size_mb} MB): {dest}", data={"path": str(dest), "size_mb": size_mb})


def _hash_file(path: Path, algorithm: str = "sha256") -> str:
    h = hashlib.new(algorithm)
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _handle_hash_or_duplicates(args: HashDupArgs) -> ToolResult:
    target = Path(args.path).expanduser().resolve()
    if not target.exists():
        return ToolResult(ok=False, summary=f"المسار غير موجود: {target}", error="Not found")
    if args.action == "hash_file":
        if not target.is_file():
            return ToolResult(ok=False, summary="المسار ليس ملفاً.", error="Expected file")
        digest = _hash_file(target, args.algorithm)
        return ToolResult(ok=True, summary=f"{args.algorithm.upper()}: {digest}", data={"path": str(target), "algorithm": args.algorithm, "hash": digest})

    if not target.is_dir():
        return ToolResult(ok=False, summary="المسار ليس مجلداً.", error="Expected directory")
    by_size: dict[int, list[Path]] = {}
    scanned = 0
    for item in target.rglob("*"):
        if scanned >= args.max_files:
            break
        if not item.is_file():
            continue
        try:
            sz = item.stat().st_size
            if sz == 0:
                continue
            by_size.setdefault(sz, []).append(item)
            scanned += 1
        except OSError:
            continue

    groups: list[dict[str, Any]] = []
    wasted_bytes = 0
    for sz, flist in by_size.items():
        if len(flist) < 2:
            continue
        by_hash: dict[str, list[str]] = {}
        for fp in flist:
            try:
                d = _hash_file(fp, args.algorithm)
                by_hash.setdefault(d, []).append(str(fp))
            except OSError:
                continue
        for d, paths in by_hash.items():
            if len(paths) >= 2:
                groups.append({"hash": d[:16], "size_mb": round(sz / (1024 * 1024), 3), "files": paths})
                wasted_bytes += sz * (len(paths) - 1)
    wasted_mb = round(wasted_bytes / (1024 * 1024), 2)
    return ToolResult(
        ok=True,
        summary=f"تم العثور على {len(groups)} مجموعة ملفات مكررة (~{wasted_mb} MB مهدورة من {scanned} ملف).",
        data={"groups": groups[:30], "wasted_mb": wasted_mb, "scanned": scanned},
    )


def register_media_pdf_tools(registry: ToolRegistry) -> None:
    """Register 5 zero-cost offline media, PDF, archive, and hashing/duplicate tools."""
    registry.register(
        name="convert_or_resize_image",
        description="Convert (png/jpg/webp/bmp/ico/pdf), resize, compress, rotate, or grayscale images offline.",
        args_model=ImageConvertArgs,
        handler=_handle_image_convert,
    )
    registry.register(
        name="pdf_utility",
        description="Offline PDF utility: merge multiple PDFs, split into single pages, extract_pages ('1-3,5'), or info.",
        args_model=PdfUtilityArgs,
        handler=_handle_pdf_utility,
    )
    registry.register(
        name="archive_tool",
        description="Compress folder/file to zip, list archive contents, or safely extract zip/tar archives.",
        args_model=ArchiveArgs,
        handler=_handle_archive,
    )
    registry.register(
        name="media_ffmpeg",
        description="Offline ffmpeg media tool: extract_audio, compress_video, convert format, trim clips, or info.",
        args_model=MediaFfmpegArgs,
        handler=_handle_media_ffmpeg,
    )
    registry.register(
        name="hash_or_find_duplicates",
        description="Compute SHA-256/MD5 checksum for a file or scan a folder to find duplicate files wasting space.",
        args_model=HashDupArgs,
        handler=_handle_hash_or_duplicates,
    )
