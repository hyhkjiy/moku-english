#!/usr/bin/env python3
"""On-demand compressed camera snapshot & ModelBest Vision client for Moku English.

Reuses the board's read-only map_demos.config / map_demos.vision modules (never
modifying /maixapp/modelbest/) with strict TLS verification pinned to the system CA
bundle when Python's default openssl cert.pem path is absent on MaixCAM2.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from o5_runner import find_o5_harness_dir

CAM_PREVIEW_PATH = Path(os.environ.get("MOKU_CAM_PREVIEW_PATH", "/tmp/moku_cam_preview.rgb"))
CAM_LATEST_JPG_PATH = Path(os.environ.get("MOKU_CAM_LATEST_JPG_PATH", "/tmp/moku_cam_latest.jpg"))
CAM_PINNED_JPG_PATH = Path(os.environ.get("MOKU_CAM_PINNED_JPG_PATH", "/tmp/moku_cam_pinned.jpg"))
SNAP_WIDTH = int(os.environ.get("MOKU_SNAP_WIDTH", "320"))
SNAP_HEIGHT = int(os.environ.get("MOKU_SNAP_HEIGHT", "240"))
SNAP_QUALITY = max(20, min(70, int(os.environ.get("MOKU_SNAP_QUALITY", "38"))))
PRIMARY_VISION_MODEL = os.environ.get("MOKU_VISION_MODEL", "MiniCPM-V-4.7-35B-A3B")
FALLBACK_VISION_MODEL = "MiniCPM-V-4.7-1B"

PINNED_MAX_AGE_S = 25.0
LIVE_MAX_AGE_S = 4.0
MAX_SNAP_BYTES = 128 * 1024
DEFAULT_VISION_TIMEOUT_S = 12.5
SYSTEM_CA_FILE = "/etc/ssl/certs/ca-certificates.crt"

_FINE_FOCUS_RE = re.compile(
    r"(?:\b(?:text|label|word|words|read|reading|title|brand|logo|ingredient|ingredients|price|number|numbers|"
    r"date|detail|details|small|tiny|fine|screen|cover|writing|written|print|printed|font|menu|sign|letter|"
    r"letters|code|barcode|qr|caption|packaging|nutrition|spec|specs|tag|stamp|serial|heading)\b|"
    r"文字|字|标签|细节|成分|价格|标题|书名|牌子|品牌|内容|写着|上面写|屏幕|封面)",
    re.IGNORECASE,
)


def focus_requires_fresh_describe(focus: str) -> bool:
    """Return True when focus requests specific detail inspection that shouldn't reuse a generic focus='' cache."""
    clean = " ".join(str(focus or "").split()).strip()
    if not clean:
        return False
    return bool(_FINE_FOCUS_RE.search(clean))

_BASE_PROMPT = (
    "You are the eyes of Moku, a friendly English-speaking desk pet. "
    "Describe what is shown in this compressed camera snapshot in 1-2 short, vivid English sentences "
    "(under 45 words): name the main object(s), colors, notable details, or visible text."
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _build_strict_ssl_context() -> ssl.SSLContext:
    cafile = SYSTEM_CA_FILE if Path(SYSTEM_CA_FILE).is_file() else None
    return ssl.create_default_context(cafile=cafile)


def _build_strict_opener(timeout_cap_s: float = 9.0) -> Callable[..., Any]:
    ctx = _build_strict_ssl_context()
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), _NoRedirect)

    def _open(request, timeout: float = 9.0):
        return opener.open(request, timeout=min(float(timeout), timeout_cap_s))

    return _open


class _KeepAliveHTTPSClient:
    """Thread-safe single-connection Keep-Alive HTTPS client with strict TLS and no redirects."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._conn: http.client.HTTPSConnection | None = None
        self._host = ""
        self._port = 443
        self._ctx = _build_strict_ssl_context()

    def _parse_https_url(self, url: str) -> tuple[str, int, str]:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError(f"Expected https URL, got: {url!r}")
        host = parsed.hostname
        port = parsed.port or 443
        target = parsed.path or "/"
        if parsed.query:
            target = f"{target}?{parsed.query}"
        return host, port, target

    def _close_locked(self) -> None:
        conn = self._conn
        self._conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _ensure_conn_locked(self, host: str, port: int, timeout: float) -> http.client.HTTPSConnection:
        if self._conn is not None and (self._host != host or self._port != port):
            self._close_locked()
        if self._conn is None:
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=self._ctx)
            conn.connect()
            self._conn = conn
            self._host = host
            self._port = port
        elif self._conn.sock is not None:
            self._conn.sock.settimeout(timeout)
        return self._conn

    def prewarm(self, url: str, timeout: float = 6.0) -> bool:
        try:
            host, port, _ = self._parse_https_url(url)
            with self._lock:
                self._ensure_conn_locked(host, port, max(1.0, float(timeout)))
            return True
        except Exception:
            with self._lock:
                self._close_locked()
            return False

    def post_json(
        self,
        url: str,
        body: bytes,
        headers: dict[str, str],
        timeout: float = DEFAULT_VISION_TIMEOUT_S,
    ) -> dict[str, Any]:
        host, port, target = self._parse_https_url(url)
        req_headers = dict(headers)
        req_headers["Connection"] = "keep-alive"
        req_headers["Content-Length"] = str(len(body))
        deadline = time.monotonic() + max(1.0, float(timeout))
        last_exc: Exception | None = None

        for attempt in range(2):
            remaining = deadline - time.monotonic()
            if remaining <= 0.5:
                break
            with self._lock:
                try:
                    conn = self._ensure_conn_locked(host, port, remaining)
                    conn.request("POST", target, body=body, headers=req_headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    status = resp.status
                    reason = resp.reason
                    if resp.will_close:
                        self._close_locked()
                except (http.client.HTTPException, BrokenPipeError, ConnectionResetError) as exc:
                    self._close_locked()
                    last_exc = exc
                    if attempt == 0:
                        continue
                    raise
                except Exception:
                    self._close_locked()
                    raise

            if status >= 400:
                snippet = raw.decode("utf-8", errors="ignore")[:180]
                raise urllib.error.HTTPError(url, status, f"{reason}: {snippet}", {}, None)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Unexpected non-object JSON response")
            return data

        if last_exc is not None:
            raise last_exc
        raise TimeoutError("Vision HTTPS request timed out")

    def close(self) -> None:
        with self._lock:
            self._close_locked()


def _is_timeout_error(exc: Exception) -> bool:
    return isinstance(exc, (TimeoutError, ssl.SSLError)) and "timed out" in str(exc).lower() or isinstance(exc, TimeoutError)


def _is_valid_jpeg(raw: bytes) -> bool:
    return (
        isinstance(raw, bytes)
        and 4 <= len(raw) <= MAX_SNAP_BYTES
        and raw.startswith(b"\xff\xd8")
        and raw.endswith(b"\xff\xd9")
    )


def _describe_via_map_demos(
    jpeg_bytes: bytes,
    prompt: str,
    harness_dir: Path | None = None,
    http_client: _KeepAliveHTTPSClient | None = None,
    timeout_s: float = DEFAULT_VISION_TIMEOUT_S,
) -> tuple[str, str]:
    hdir = harness_dir or find_o5_harness_dir()
    if hdir is None:
        raise RuntimeError("map_demos unavailable (no executable o5-harness-rs dir found)")
    hdir_str = str(hdir)
    if hdir_str not in sys.path:
        sys.path.insert(0, hdir_str)
    from map_demos import config, devsig, vision  # type: ignore[import-not-found]

    creds = config.credentials()
    relay = config.relay_enabled()
    deadline = time.monotonic() + max(2.0, float(timeout_s))
    models = [PRIMARY_VISION_MODEL]
    if FALLBACK_VISION_MODEL not in models:
        models.append(FALLBACK_VISION_MODEL)

    last_exc: Exception | None = None
    for idx, model_id in enumerate(models):
        remaining = deadline - time.monotonic()
        if idx > 0 and remaining < 3.0:
            break
        try:
            if not relay and http_client is not None:
                url = vision.chat_url()
                payload = vision.vision_request(jpeg_bytes, prompt, model=model_id)
                if creds.signer is not None:
                    signed = devsig.build(creds.signer, "POST", url, payload=payload, api_key=creds.api_key)
                    req_url, req_body, req_headers = signed.url, signed.body, signed.headers
                else:
                    req_url = url
                    req_body = json.dumps(payload).encode("utf-8")
                    req_headers = {
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {creds.api_key}",
                    }
                data = http_client.post_json(req_url, req_body, req_headers, timeout=remaining)
                text = data["choices"][0]["message"]["content"]
            else:
                opener = _build_strict_opener(timeout_cap_s=max(2.0, remaining))
                text = vision.describe_jpeg(
                    creds.api_key,
                    jpeg_bytes,
                    prompt,
                    opener=opener,
                    signer=creds.signer,
                    model=model_id,
                )
            cleaned = " ".join(str(text or "").split()).strip()
            if cleaned:
                return cleaned, model_id
            last_exc = ValueError(f"Empty response from {model_id}")
        except Exception as exc:
            last_exc = exc
            if _is_timeout_error(exc):
                break
    raise RuntimeError(f"All vision models failed: {last_exc}")


class VisionSnapshotService:
    """Manages optional user-pinned snapshots, TLS prewarming, and on-demand compressed JPEG inspection."""

    def __init__(
        self,
        latest_jpg_path: Path | None = None,
        pinned_jpg_path: Path | None = None,
        describe_fn: Callable[[bytes, str], tuple[str, str] | str] | None = None,
        harness_dir: Path | None = None,
        snap_width: int = SNAP_WIDTH,
        snap_height: int = SNAP_HEIGHT,
        snap_quality: int = SNAP_QUALITY,
        on_busy_change: Callable[[bool], None] | None = None,
    ) -> None:
        self.latest_jpg_path = Path(latest_jpg_path) if latest_jpg_path is not None else CAM_LATEST_JPG_PATH
        self.pinned_jpg_path = Path(pinned_jpg_path) if pinned_jpg_path is not None else CAM_PINNED_JPG_PATH
        self._describe_fn = describe_fn
        self.harness_dir = harness_dir
        self.snap_width = int(snap_width)
        self.snap_height = int(snap_height)
        self.snap_quality = max(20, min(70, int(snap_quality)))
        self._on_busy_change = on_busy_change
        self._http_client = _KeepAliveHTTPSClient()
        self._cache_lock = threading.Lock()
        self._pinned_job: dict[str, Any] | None = None
        self._job_seq = 0

    def prewarm(self) -> None:
        """Warm up TLS connection to the vision endpoint in the background (0 tokens spent)."""
        if self._describe_fn is not None:
            return

        def _warm() -> None:
            try:
                hdir = self.harness_dir or find_o5_harness_dir()
                if hdir is None:
                    return
                hdir_str = str(hdir)
                if hdir_str not in sys.path:
                    sys.path.insert(0, hdir_str)
                from map_demos import config, vision  # type: ignore[import-not-found]

                if config.relay_enabled():
                    return
                self._http_client.prewarm(vision.chat_url(), timeout=6.0)
            except Exception:
                pass

        threading.Thread(target=_warm, name="moku-vision-prewarm", daemon=True).start()

    def _notify_busy(self, active: bool) -> None:
        cb = self._on_busy_change
        if cb is not None:
            try:
                cb(bool(active))
            except Exception:
                pass

    def _run_describe(self, raw: bytes, focus: str = "") -> tuple[str, str, int]:
        focus_clean = " ".join(str(focus or "").split()).strip()[:120]
        prompt = _BASE_PROMPT
        if focus_clean:
            prompt = f"{prompt} Focus especially on: {focus_clean}."

        self._notify_busy(True)
        t0 = time.monotonic()
        try:
            if self._describe_fn is not None:
                out = self._describe_fn(raw, prompt)
                if isinstance(out, tuple):
                    obs_raw, model_id = out[0], out[1]
                else:
                    obs_raw, model_id = str(out), PRIMARY_VISION_MODEL
            else:
                obs_raw, model_id = _describe_via_map_demos(
                    raw,
                    prompt,
                    harness_dir=self.harness_dir,
                    http_client=self._http_client,
                    timeout_s=DEFAULT_VISION_TIMEOUT_S,
                )
        finally:
            self._notify_busy(False)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        obs = " ".join(str(obs_raw or "").split()).strip()
        if len(obs) > 360:
            obs = obs[:357].rstrip() + "..."
        if not obs:
            raise ValueError("Vision snapshot returned an empty observation")
        return obs, str(model_id or PRIMARY_VISION_MODEL), elapsed_ms

    def latest_jpg_info(self) -> tuple[bool, int]:
        try:
            if not self.latest_jpg_path.is_file():
                return (False, 0)
            st = self.latest_jpg_path.stat()
            fresh = (time.time() - st.st_mtime) <= LIVE_MAX_AGE_S
            valid_size = 4 <= st.st_size <= MAX_SNAP_BYTES
            return (bool(fresh and valid_size), int(st.st_size))
        except OSError:
            return (False, 0)

    def _read_fresh_jpeg(self, path: Path, max_age_s: float) -> bytes | None:
        try:
            if not path.is_file():
                return None
            st = path.stat()
            if (time.time() - st.st_mtime) > max_age_s:
                return None
            if st.st_size < 4 or st.st_size > MAX_SNAP_BYTES:
                return None
            raw = path.read_bytes()
            return raw if _is_valid_jpeg(raw) else None
        except OSError:
            return None

    def _run_prefetch(self, job: dict[str, Any]) -> None:
        try:
            obs, model_id, elapsed_ms = self._run_describe(job["bytes"], focus="")
            job["result"] = (obs, model_id, elapsed_ms)
        except Exception as exc:
            job["error"] = str(exc)
        finally:
            job["done_ev"].set()

    def pin_current_snapshot(self) -> dict[str, Any]:
        raw = self._read_fresh_jpeg(self.latest_jpg_path, LIVE_MAX_AGE_S)
        if raw is None:
            return {"ok": False, "error": "Camera frame not ready yet"}
        tmp = self.pinned_jpg_path.with_name(self.pinned_jpg_path.name + ".tmp")
        try:
            self.pinned_jpg_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(raw)
            os.replace(tmp, self.pinned_jpg_path)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return {"ok": False, "error": f"Failed to pin snapshot: {exc}"}

        with self._cache_lock:
            self._job_seq += 1
            job: dict[str, Any] = {
                "id": self._job_seq,
                "bytes": raw,
                "created_at": time.time(),
                "done_ev": threading.Event(),
                "result": None,
                "error": None,
            }
            self._pinned_job = job
        threading.Thread(target=self._run_prefetch, args=(job,), name=f"moku-snap-prefetch-{job['id']}", daemon=True).start()

        return {
            "ok": True,
            "bytes": len(raw),
            "resolution": f"{self.snap_width}x{self.snap_height}",
            "quality": self.snap_quality,
            "prefetching": True,
        }

    def look_at_camera(self, focus: str = "", session_mode: str = "omni") -> dict[str, Any]:
        if str(session_mode or "").strip().lower() != "omni":
            return {
                "ok": False,
                "error": "Camera is off in Audio mode. Switch to Omni mode to show objects.",
            }

        source = ""
        cached_job: dict[str, Any] | None = None
        raw = self._read_fresh_jpeg(self.pinned_jpg_path, PINNED_MAX_AGE_S)
        if raw is not None:
            source = "pinned"
            try:
                self.pinned_jpg_path.unlink(missing_ok=True)
            except OSError:
                pass
            with self._cache_lock:
                job = self._pinned_job
                if (
                    job is not None
                    and job.get("bytes") == raw
                    and (time.time() - float(job.get("created_at") or 0.0)) <= PINNED_MAX_AGE_S
                ):
                    cached_job = job
                    self._pinned_job = None
        else:
            raw = self._read_fresh_jpeg(self.latest_jpg_path, LIVE_MAX_AGE_S)
            if raw is not None:
                source = "live"

        if raw is None:
            return {
                "ok": False,
                "error": "Camera is still warming up; try again in a second.",
            }

        bypass_for_focus = bool(cached_job is not None and focus_requires_fresh_describe(focus))
        if cached_job is not None and not bypass_for_focus:
            if cached_job["done_ev"].wait(timeout=13.0) and cached_job.get("result") is not None:
                obs, model_id, elapsed_ms = cached_job["result"]
                return {
                    "ok": True,
                    "observation": obs,
                    "source": source,
                    "cached": True,
                    "focus_bypass": False,
                    "bytes": len(raw),
                    "resolution": f"{self.snap_width}x{self.snap_height}",
                    "quality": self.snap_quality,
                    "model": model_id,
                    "elapsed_ms": elapsed_ms,
                }

        try:
            obs, model_id, elapsed_ms = self._run_describe(raw, focus=focus)
        except Exception as exc:
            return {"ok": False, "error": f"Vision snapshot failed: {exc}"[:160]}

        return {
            "ok": True,
            "observation": obs,
            "source": source,
            "cached": False,
            "focus_bypass": bypass_for_focus,
            "bytes": len(raw),
            "resolution": f"{self.snap_width}x{self.snap_height}",
            "quality": self.snap_quality,
            "model": model_id,
            "elapsed_ms": elapsed_ms,
        }

    def cleanup_files(self) -> None:
        with self._cache_lock:
            self._pinned_job = None
        self._http_client.close()
        for p in (
            self.pinned_jpg_path,
            self.pinned_jpg_path.with_name(self.pinned_jpg_path.name + ".tmp"),
        ):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
