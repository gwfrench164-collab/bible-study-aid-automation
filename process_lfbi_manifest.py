

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
import time
from pipeline_support import atomic_write_text, excluded_resource
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse, unquote

try:
    import requests
except ImportError:  # handled at runtime
    requests = None


# ------------------------------------------------------------
# LFBI Manifest Processor
# ------------------------------------------------------------
#
# Input:
#   02_LFBI/<Course>/course_manifest_raw.json
#
# Output:
#   02_LFBI/<Course>/Week_##/... folders
#   transcripts from YouTube captions first, Whisper fallback
#   downloaded Moodle resources when a cookies.txt file is supplied
#   download_queue.html when automatic Moodle download is not possible
#
# Office 365 / Moodle note:
#   This script does NOT try to log into Moodle. That is intentionally avoided
#   because Office 365 SSO is fragile to automate. Instead, it can use a
#   browser-exported cookies.txt file if you provide one. If not, it creates a
#   clickable download queue so you can use your already-logged-in browser.
# ------------------------------------------------------------

BASE = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/Bible_Study_Aid"
LFBI_ROOT = BASE / "02_LFBI"
WORK_ROOT = BASE / "98_Automation" / "lfbi_work"

SKIP_KINDS = {"skip"}
RESOURCE_SUBDIRS = {
    "handout": "handouts",
    "slides": "slides",
    "appendix": "appendices",
    "pdf": "additional_materials",
    "resource": "additional_materials",
    "other": "additional_materials",
}

LOCAL_DUPLICATE_SEARCH_ROOTS = [
    BASE / "02_LFBI",
    BASE / "03_Sermon_Notes",
    BASE / "04_Commentaries",
    BASE / "04_Books_Commentaries",
    Path.home() / "Documents/Spiritual/Reference",
    Path.home() / "Documents/Spiritual/LFBI",
]


DUPLICATE_EXTENSIONS = {".pdf", ".ppt", ".pptx", ".doc", ".docx", ".txt", ".rtf"}

GENERIC_DUPLICATE_TITLES = {
    "handout",
    "handouts",
    "slide",
    "slides",
    "slideshow",
    "resource",
    "resources",
    "file",
    "download",
    "document",
    "documents",
    "pdf",
    "ppt",
    "pptx",
    "doc",
    "docx",
    "rtf",
    "txt",
}

GENERIC_DUPLICATE_WORDS = GENERIC_DUPLICATE_TITLES | {
    "lesson",
    "lessons",
    "lecture",
    "lectures",
    "notes",
    "note",
    "class",
    "course",
    "materials",
    "material",
}



def slugify(value: str) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"[^A-Za-z0-9._ -]+", "", value)
    value = value.strip().replace(" ", "_")
    value = re.sub(r"_+", "_", value)
    return value or "resource"


def normalize_match_text(value: str) -> str:
    value = html.unescape(value or "").lower()
    value = re.sub(r"\.[a-z0-9]{1,6}$", "", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    value = re.sub(r"\b(pdf|ppt|pptx|doc|docx|rtf|txt|download|file|resource|resources|handout|handouts|slide|slides|slideshow|document|documents)\b", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value


def has_specific_duplicate_identifier(value: str) -> bool:
    """Return True only when the normalized text has something specific enough to compare."""
    words = value.split()
    if not words:
        return False

    if value in GENERIC_DUPLICATE_TITLES:
        return False

    meaningful_words = [word for word in words if word not in GENERIC_DUPLICATE_WORDS]
    if not meaningful_words:
        return False

    # Specific lesson markers such as "Acts 1" or "Appendix 3" are useful.
    # A bare week number like "Week 5" is not specific enough because many courses
    # have unrelated Week 5 handouts/slides.
    if re.search(r"\b(acts?|appendix|appendices|appendex)\s+\d+\b", value):
        return True

    if re.search(r"\bweek\s+\d+\b", value):
        weekless_words = [word for word in meaningful_words if word != "week" and not word.isdigit()]
        return len(weekless_words) >= 2

    # Avoid matching a single generic-ish word across the whole local library.
    if len(meaningful_words) < 2:
        return False

    return True


def word_sequence_contains(haystack: str, needle: str) -> bool:
    """Return True when needle appears as a complete word sequence inside haystack."""
    haystack_words = haystack.split()
    needle_words = needle.split()
    if not haystack_words or not needle_words:
        return False
    if len(needle_words) > len(haystack_words):
        return False

    for start in range(0, len(haystack_words) - len(needle_words) + 1):
        if haystack_words[start:start + len(needle_words)] == needle_words:
            return True
    return False


def duplicate_names_match(candidate: str, existing_name: str) -> bool:
    """Match normalized duplicate names without partial-number matches like Acts 1 -> Acts 10."""
    if not candidate or not existing_name:
        return False
    if candidate == existing_name:
        return True
    return word_sequence_contains(existing_name, candidate) or word_sequence_contains(candidate, existing_name)


def resource_candidate_names(resource: dict) -> list[str]:
    candidates = []
    title = resource.get("title", "")
    url = resource.get("url", "")

    if title:
        candidates.append(title)

    parsed_name = Path(unquote(urlparse(url).path)).name if url else ""
    if parsed_name:
        candidates.append(parsed_name)

    normalized = []
    for candidate in candidates:
        match_text = normalize_match_text(candidate)
        if not match_text:
            continue
        if len(match_text) < 6:
            continue
        if not has_specific_duplicate_identifier(match_text):
            continue
        normalized.append(match_text)
    return normalized


def scan_existing_library_files() -> list[dict]:
    files = []
    for root in LOCAL_DUPLICATE_SEARCH_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in DUPLICATE_EXTENSIONS:
                continue
            normalized_name = normalize_match_text(path.name)
            if not has_specific_duplicate_identifier(normalized_name):
                continue
            files.append({
                "path": path,
                "normalized_name": normalized_name,
            })
    return files


def find_existing_resource(resource: dict, existing_files: list[dict]) -> Optional[Path]:
    candidates = resource_candidate_names(resource)
    matches = {item["path"] for candidate in candidates for item in existing_files
               if duplicate_names_match(candidate, item["normalized_name"])}
    if len(matches) == 1:
        return next(iter(matches))
    if matches:
        from import_lfbi_downloads import file_hash
        if len({file_hash(path) for path in matches}) == 1:
            return sorted(matches)[0]
        print(f"[WARN] Multiple different local candidates for {resource.get('title')}; leaving unresolved.")
    return None


def normalize_course_title(title: str) -> str:
    title = html.unescape(title or "LFBI Course").strip()
    title = re.sub(r"^Course:\s*", "", title, flags=re.IGNORECASE)
    return title.strip() or "LFBI Course"


def canonical_course_key(title: str) -> str:
    """Identify the same LFBI class across different enrollment terms."""
    value = normalize_course_title(title)
    value = re.sub(r"\([^)]*\b[A-Z]{2,}\s*\d{2,4}\b[^)]*\)", " ", value, flags=re.IGNORECASE)
    value = re.sub(r"\b(spring|summer|fall|autumn|winter)\s+\d{4}\b", " ", value, flags=re.IGNORECASE)
    value = re.sub(r"\b20\d{2}\b", " ", value)
    value = re.sub(r"\b(retake|second attempt|attempt\s*\d+)\b", " ", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+", " ", value).strip(" -–—:_")
    return normalize_match_text(value) or normalize_match_text(title)


def reusable_video_transcripts(manifest: dict, course_root: Path) -> tuple[dict[str, dict], dict[int, dict]]:
    """Find prior transcripts by exact video URL or same-course week."""
    current_key = canonical_course_key(manifest.get("course_title", ""))
    by_url: dict[str, dict] = {}
    by_week: dict[int, dict] = {}

    for summary_path in LFBI_ROOT.rglob("course_manifest_processed.json"):
        is_current_course = summary_path.parent == course_root
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue

        prior_title = summary.get("course_title", summary_path.parent.name)
        same_course = canonical_course_key(prior_title) == current_key
        for video in summary.get("processed_videos", []):
            transcript_value = video.get("transcript_path")
            if not transcript_value:
                continue
            transcript_path = Path(transcript_value)
            if not transcript_path.is_absolute():
                transcript_path = BASE / transcript_path
            if not transcript_path.is_file() or transcript_path.stat().st_size == 0:
                continue

            reusable = {
                "transcript_path": transcript_path,
                "course_title": prior_title,
                "week_number": video.get("week_number"),
            }
            if video.get("url"):
                by_url.setdefault(video["url"], reusable)
            if not is_current_course and same_course and isinstance(video.get("week_number"), int):
                by_week.setdefault(video["week_number"], reusable)

        # Some early processed courses have transcripts on disk but no video
        # entries in their processed manifest. Retakes can still reuse them.
        if not is_current_course and same_course:
            for transcript_path in summary_path.parent.glob("Week_*/transcripts/*.txt"):
                week_match = re.search(r"\bWeek[_ -]*(\d+)(?!\d)", str(transcript_path), re.IGNORECASE)
                if not week_match:
                    continue
                week_number = int(week_match.group(1))
                by_week.setdefault(week_number, {
                    "transcript_path": transcript_path,
                    "course_title": prior_title,
                    "week_number": week_number,
                })

    return by_url, by_week


def week_number_from_title(value: str) -> Optional[int]:
    match = re.search(r"\b(?:Week|Wk)[_\s-]*(\d+)(?!\d)", value or "", re.IGNORECASE)
    if not match:
        return None
    return int(match.group(1))

def canonical_week_title(manifest: dict, week_number: int) -> str:
    weeks = manifest.get("weeks", [])
    for week in weeks:
        if week_number_from_title(week) == week_number:
            cleaned = re.sub(r"\s+", " ", week).strip()
            cleaned = re.sub(r"\b(?:week|wk)[_\s-]*\d+(?!\d)", "", cleaned, flags=re.IGNORECASE).strip(" -–:_")

            # Ignore Moodle instruction labels that are not actual lesson titles.
            if re.search(r"watch\s+(the\s+)?lecture\s+first", cleaned, re.IGNORECASE):
                return ""

            if cleaned and not re.search(r"\b(handout|slides?|ppt|quiz|assignment|exam)\b", cleaned, re.IGNORECASE):
                return cleaned
    return ""


def infer_week_number_from_resource(resource: dict, fallback: Optional[int] = None) -> Optional[int]:
    text = f"{resource.get('title', '')} {resource.get('url', '')}"
    found = week_number_from_title(text)
    if found is not None:
        return found
    return fallback


def clean_filename_from_response(response, fallback_title: str, url: str) -> str:
    content_disposition = response.headers.get("content-disposition", "") if response is not None else ""
    filename_match = re.search(r'filename\*?=(?:UTF-8\'\')?["\']?([^"\';]+)', content_disposition, re.IGNORECASE)
    if filename_match:
        return slugify(unquote(filename_match.group(1)))

    url_name = Path(unquote(urlparse(url).path)).name
    if url_name and "." in url_name:
        return slugify(url_name)

    title = fallback_title or "resource"
    filename = slugify(title)
    if not Path(filename).suffix:
        filename += ".pdf"
    return filename


def run_command(command: list[str], cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
    print("[CMD]", " ".join(command))
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=True,
        check=False,
    )


def ensure_week_dirs(course_root: Path, week_number: int, week_title: Optional[str] = None) -> dict[str, Path]:
    if week_title:
        week_slug = f"Week_{week_number:02d}_{slugify(week_title)}"
    else:
        week_slug = f"Week_{week_number:02d}"

    week_root = course_root / week_slug
    dirs = {
        "week_root": week_root,
        "handouts": week_root / "handouts",
        "slides": week_root / "slides",
        "appendices": week_root / "appendices",
        "additional_materials": week_root / "additional_materials",
        "transcripts": week_root / "transcripts",
        "metadata": week_root / "metadata",
        "work": WORK_ROOT / course_root.name / week_slug,
    }
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    return dirs


def load_manifest(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_netscape_cookies(cookies_path: Optional[Path]):
    if not cookies_path:
        return None
    if requests is None:
        raise RuntimeError("The 'requests' package is required for cookie-based downloads. Install it with: python3 -m pip install requests")
    if not cookies_path.exists():
        raise FileNotFoundError(f"cookies.txt not found: {cookies_path}")

    jar = requests.cookies.RequestsCookieJar()
    for line in cookies_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        # Browsers write HttpOnly cookies (usually the login session) as "#HttpOnly_<domain>".
        # Every other line starting with "#" is a comment.
        http_only = line.startswith("#HttpOnly_")
        if http_only:
            line = line[len("#HttpOnly_"):]
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, path, secure, expires, name, value = parts[:7]
        jar.set(name, value, domain=domain, path=path, secure=(secure.upper() == "TRUE"))
    return jar


def download_resource(resource: dict, destination_dir: Path, cookies_jar=None) -> Optional[Path]:
    if requests is None:
        print("[WARN] requests is not installed; cannot download Moodle resources automatically.")
        return None

    url = resource.get("url")
    title = resource.get("title", "resource")
    if not url:
        return None

    try:
        response = requests.get(url, cookies=cookies_jar, allow_redirects=True, timeout=60)
    except Exception as exc:
        print(f"[WARN] Download failed for {title}: {exc}")
        return None

    content_type = response.headers.get("content-type", "").lower()
    if response.status_code >= 400:
        print(f"[WARN] Download HTTP {response.status_code} for {title}: {url}")
        return None

    if "text/html" in content_type or response.content.lstrip().lower().startswith((b"<!doctype html", b"<html")):
        print(f"[WARN] Moodle login page received instead of file for {title}. Cookies are missing or expired.")
        return None

    filename = Path(clean_filename_from_response(response, title, response.url or url)).name
    destination = destination_dir / filename
    if not response.content:
        return None
    if destination.exists():
        if destination.read_bytes() == response.content:
            return destination
        print(f"[WARN] Existing file differs; leaving resource queued: {destination}")
        return None
    with destination.open("xb") as output:
        output.write(response.content)
    print(f"[OK] Downloaded {resource.get('kind', 'resource')}: {destination}")
    return destination


def normalize_caption_text(text: str) -> str:
    lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.upper() == "WEBVTT":
            continue
        if re.match(r"^\d+$", line):
            continue
        if "-->" in line:
            continue
        if line.startswith("NOTE "):
            continue
        line = re.sub(r"<[^>]+>", "", line)
        line = line.replace("&nbsp;", " ")
        if lines and lines[-1] == line:
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def find_first_matching_file(folder: Path, patterns: tuple[str, ...]) -> Optional[Path]:
    for path in sorted(folder.iterdir()):
        if path.is_file() and any(path.name.endswith(pattern) for pattern in patterns):
            return path
    return None


def yt_dlp_command() -> list[str]:
    """Use the installed yt-dlp executable, falling back to the Python module."""
    executable = shutil.which("yt-dlp")
    if executable:
        return [executable]
    return [sys.executable, "-m", "yt_dlp"]


def try_youtube_captions(video_url: str, transcript_dir: Path, work_dir: Path, title: str) -> Optional[Path]:
    work_dir = work_dir / slugify(title)
    work_dir.mkdir(parents=True, exist_ok=True)
    output_template = work_dir / slugify(title)
    command = yt_dlp_command() + [
        "--socket-timeout",
        "15",
        "--retries",
        "1",
        "--fragment-retries",
        "1",
        "--skip-download",
        "--write-auto-subs",
        "--write-subs",
        "--sub-langs",
        "en-orig",
        "--convert-subs",
        "vtt",
        "-o",
        str(output_template) + ".%(ext)s",
        video_url,
    ]
    result = run_command(command)
    if result.returncode != 0:
        if result.stderr:
            print(result.stderr.strip())

    caption_file = find_first_matching_file(work_dir, (".en.vtt", ".vtt", ".en-US.vtt", ".en-orig.vtt"))
    if not caption_file:
        fallback_command = ["en" if value == "en-orig" else value for value in command]
        fallback_result = run_command(fallback_command)
        if fallback_result.returncode != 0 and fallback_result.stderr:
            print(fallback_result.stderr.strip())
        caption_file = find_first_matching_file(work_dir, (".en.vtt", ".vtt", ".en-US.vtt", ".en-orig.vtt"))
    if not caption_file:
        return None

    transcript_text = normalize_caption_text(caption_file.read_text(encoding="utf-8", errors="ignore"))
    if not transcript_text:
        return None

    transcript_path = transcript_dir / f"{slugify(title)}.txt"
    atomic_write_text(transcript_path, transcript_text + "\n")
    print(f"[OK] Saved transcript from captions: {transcript_path}")
    return transcript_path


def try_whisper_fallback(video_url: str, transcript_dir: Path, work_dir: Path, title: str) -> Optional[Path]:
    work_dir = work_dir / slugify(title)
    work_dir.mkdir(parents=True, exist_ok=True)
    audio_template = work_dir / f"{slugify(title)}_audio"
    download_command = yt_dlp_command() + [
        "--socket-timeout",
        "15",
        "--retries",
        "1",
        "--fragment-retries",
        "1",
        "-f",
        "bestaudio/best",
        "-o",
        str(audio_template) + ".%(ext)s",
        video_url,
    ]
    download_result = run_command(download_command)
    if download_result.returncode != 0:
        if download_result.stderr:
            print(download_result.stderr.strip())
        return None

    audio_file = find_first_matching_file(work_dir, (".m4a", ".mp3", ".webm", ".mp4", ".opus"))
    if not audio_file:
        return None

    command = [
        "whisper",
        str(audio_file),
        "--model",
        "base",
        "--language",
        "en",
        "--output_format",
        "txt",
        "--output_dir",
        str(transcript_dir),
    ]
    result = run_command(command)
    if result.returncode != 0:
        if result.stderr:
            print(result.stderr.strip())
        return None

    txt_output = transcript_dir / f"{audio_file.stem}.txt"
    if txt_output.exists():
        final_path = transcript_dir / f"{slugify(title)}.txt"
        if final_path.exists():
            final_path.unlink()
        txt_output.rename(final_path)
        print(f"[OK] Saved transcript from Whisper fallback: {final_path}")
        return final_path
    return None

def process_videos(manifest: dict, course_root: Path, captions_only: bool = False) -> list[dict]:
    video_items = manifest.get("video_items")
    if video_items:
        videos = [
            item if isinstance(item, dict) else {"url": item}
            for item in video_items
        ]
    else:
        videos = [{"url": url} for url in manifest.get("youtube_links", [])]
    processed = []
    reusable_by_url, reusable_by_week = reusable_video_transcripts(manifest, course_root)

    for index, video_item in enumerate(videos, start=1):
        video_url = video_item.get("url")
        if not video_url:
            continue
        week_number = int(video_item.get("week_number") or index)
        part_number = video_item.get("part_number")
        canonical_title = video_item.get("week_title") or canonical_week_title(manifest, week_number)
        reusable = reusable_by_url.get(video_url)
        # A matching course/week alone does not prove identical lecture content.
        if reusable:
            transcript_path = reusable["transcript_path"]
            print(
                f"[FOUND] Reusing Week {week_number:02d} transcript from prior enrollment: "
                f"{reusable['course_title']} -> {transcript_path}"
            )
            processed.append({
                "week_number": week_number,
                "week_title": canonical_title or f"Week {week_number}",
                "url": video_url,
                "transcript_path": str(transcript_path.relative_to(BASE)) if transcript_path.is_relative_to(BASE) else str(transcript_path),
                "strategy": "retake_reuse",
                "reused_from_course": reusable["course_title"],
            })
            continue

        dirs = ensure_week_dirs(course_root, week_number, canonical_title)

        title = f"{normalize_course_title(manifest.get('course_title'))} - Week {week_number:02d}"
        if part_number:
            title += f" - Part {part_number}"

        transcript_path = try_youtube_captions(video_url, dirs["transcripts"], dirs["work"], title)
        strategy = "captions"
        if transcript_path is None and captions_only:
            strategy = "captions_unavailable"
        elif transcript_path is None:
            print(f"[INFO] Falling back to Whisper for Week {week_number:02d}...")
            transcript_path = try_whisper_fallback(video_url, dirs["transcripts"], dirs["work"], title)
            strategy = "whisper" if transcript_path else "failed"

        processed.append({
            "week_number": week_number,
            "week_title": canonical_title or f"Week {week_number}",
            "part_number": part_number,
            "url": video_url,
            "transcript_path": str(transcript_path.relative_to(BASE)) if transcript_path else None,
            "strategy": strategy,
        })
        time.sleep(1)

    return processed


def process_resources(manifest: dict, course_root: Path, cookies_jar=None) -> tuple[list[dict], list[dict], list[dict]]:
    resources = [r for r in manifest.get("resources", []) if not excluded_resource(r)]
    weeks = manifest.get("weeks", [])
    downloaded = []
    queued = []
    already_available = []

    existing_files = scan_existing_library_files()
    print(f"[INFO] Scanned {len(existing_files)} existing local files for LFBI duplicate checks.")

    for index, resource in enumerate(resources, start=1):
        week_number = infer_week_number_from_resource(resource)
        kind = resource.get("kind", "resource")

        declared_existing = resource.get("satisfied_by_local_path")
        if declared_existing:
            declared_path = Path(declared_existing)
            if not declared_path.is_absolute():
                declared_path = BASE / declared_path
            if declared_path.exists():
                already_available.append({
                    **resource,
                    "existing_path": str(declared_path),
                    "existing_path_relative_to_base": str(declared_path.relative_to(BASE)) if declared_path.is_relative_to(BASE) else None,
                })
                print(f"[FOUND] Declared equivalent already available: {resource.get('title', 'Untitled')} -> {declared_path}")
                continue

        existing_path = find_existing_resource(resource, existing_files)
        if existing_path:
            already_available.append({
                **resource,
                "existing_path": str(existing_path),
                "existing_path_relative_to_base": str(existing_path.relative_to(BASE)) if str(existing_path).startswith(str(BASE)) else None,
            })
            print(f"[FOUND] Already available locally: {resource.get('title', 'Untitled')} -> {existing_path}")
            continue

        if week_number is None:
            downloaded_path = None
            destination_dir = course_root / "Unassigned_Resources" / RESOURCE_SUBDIRS.get(kind, "additional_materials")
            destination_dir.mkdir(parents=True, exist_ok=True)
            if cookies_jar:
                downloaded_path = download_resource(resource, destination_dir, cookies_jar=cookies_jar)

            if downloaded_path:
                downloaded.append({
                    **resource,
                    "week_number": None,
                    "stored_path": str(downloaded_path.relative_to(BASE)),
                })
            else:
                queued.append({**resource, "week_number": None, "week_title": "Unassigned"})
            continue

        week_title = canonical_week_title(manifest, week_number)
        dirs = ensure_week_dirs(course_root, week_number, week_title)
        subdir = RESOURCE_SUBDIRS.get(kind, "additional_materials")

        downloaded_path = download_resource(resource, dirs[subdir], cookies_jar=cookies_jar) if cookies_jar else None
        if downloaded_path:
            downloaded.append({
                **resource,
                "week_number": week_number,
                "stored_path": str(downloaded_path.relative_to(BASE)),
            })
        else:
            queued.append({**resource, "week_number": week_number, "week_title": week_title})

    return downloaded, queued, already_available


def write_download_queue(course_root: Path, queued: list[dict]) -> Optional[Path]:
    if not queued:
        return None

    rows = []
    for item in queued:
        rows.append(
            "<tr>"
            f"<td>{html.escape(str(item.get('week_number') if item.get('week_number') is not None else 'Unassigned'))}</td>"
            f"<td>{html.escape(item.get('kind', 'resource'))}</td>"
            f"<td>{html.escape(item.get('title', 'Untitled'))}</td>"
            f"<td><a href=\"{html.escape(item.get('url', ''), quote=True)}\">Open/download</a></td>"
            "</tr>"
        )

    page = f"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>LFBI Download Queue</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; margin: 32px; line-height: 1.4; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ border: 1px solid #ddd; padding: 8px; vertical-align: top; }}
    th {{ background: #f4f4f4; text-align: left; }}
  </style>
</head>
<body>
  <h1>LFBI Download Queue</h1>
  <p>These resources could not be downloaded automatically. Open this file in Safari while logged into Moodle, click each link, and save the files into the matching week folder. Items marked Unassigned did not have a reliable week number in Moodle, so review those manually before saving.</p>
  <table>
    <thead><tr><th>Week</th><th>Kind</th><th>Title</th><th>Link</th></tr></thead>
    <tbody>
      {''.join(rows)}
    </tbody>
  </table>
</body>
</html>
"""
    queue_path = course_root / "download_queue.html"
    atomic_write_text(queue_path, page)
    print(f"[OK] Wrote download queue: {queue_path}")
    return queue_path


def write_processing_summary(course_root: Path, manifest: dict, downloaded: list[dict], queued: list[dict], already_available: list[dict], videos: list[dict]) -> Path:
    summary = {
        "source_type": "lfbi",
        "course_title": normalize_course_title(manifest.get("course_title", "LFBI Course")),
        "canonical_course_key": canonical_course_key(manifest.get("course_title", "LFBI Course")),
        "course_slug": course_root.name,
        "downloaded_resources": downloaded,
        "queued_resources": queued,
        "already_available_resources": already_available,
        "processed_videos": videos,
    }
    summary_path = course_root / "course_manifest_processed.json"
    atomic_write_text(summary_path, json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    print(f"[OK] Wrote processed manifest: {summary_path}")
    return summary_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Process an LFBI course manifest into organized local course material.")
    parser.add_argument("manifest", nargs="?", default=None, help="Path to course_manifest_raw.json")
    parser.add_argument("--cookies", default=None, help="Optional Netscape-format cookies.txt file for Moodle downloads")
    parser.add_argument("--skip-videos", action="store_true", help="Do not generate YouTube transcripts")
    parser.add_argument("--skip-resources", action="store_true", help="Do not process Moodle resource links")
    parser.add_argument("--captions-only", action="store_true", help="Use YouTube captions without falling back to lengthy audio transcription")
    args = parser.parse_args()

    manifest_path = Path(args.manifest) if args.manifest else LFBI_ROOT / "Course_Acts_Spring_2019" / "course_manifest_raw.json"
    if not manifest_path.exists():
        print(f"Manifest not found: {manifest_path}")
        return 1

    manifest = load_manifest(manifest_path)
    course_title = normalize_course_title(manifest.get("course_title", "LFBI Course"))
    course_slug = slugify(course_title)
    course_root = LFBI_ROOT / course_slug
    course_root.mkdir(parents=True, exist_ok=True)

    print(f"=== Processing LFBI course: {course_title} ===")
    print(f"Course root: {course_root}")

    cookies_jar = None
    if args.cookies:
        cookies_jar = load_netscape_cookies(Path(args.cookies))
        print("[OK] Loaded cookies.txt for Moodle downloads.")
    else:
        print("[INFO] No cookies.txt supplied. Moodle resources will be placed in download_queue.html if automatic download is not possible.")

    summary_path = course_root / "course_manifest_processed.json"
    existing_summary = {}
    if summary_path.exists():
        try:
            existing_summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            existing_summary = {}

    downloaded = existing_summary.get("downloaded_resources", []) if args.skip_resources else []
    queued = existing_summary.get("queued_resources", []) if args.skip_resources else []
    already_available = existing_summary.get("already_available_resources", []) if args.skip_resources else []
    if not args.skip_resources:
        downloaded, queued, already_available = process_resources(manifest, course_root, cookies_jar=cookies_jar)
        write_download_queue(course_root, queued)

    processed_videos = existing_summary.get("processed_videos", []) if args.skip_videos else []
    if not args.skip_videos:
        processed_videos = process_videos(manifest, course_root, captions_only=args.captions_only)

    write_processing_summary(course_root, manifest, downloaded, queued, already_available, processed_videos)

    print("\n=== LFBI PROCESSING COMPLETE ===")
    print(f"Already available locally: {len(already_available)}")
    print(f"Downloaded resources: {len(downloaded)}")
    print(f"Queued resources: {len(queued)}")
    print(f"Processed videos: {len(processed_videos)}")
    print("[NEXT] Re-run the main update/index pipeline after downloads/transcripts are complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
