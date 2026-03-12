#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Jimeng 4.0 image generator (Volcengine Visual) with rate limit + polling.

- Submit: CVSync2AsyncSubmitTask
- Result: CVSync2AsyncGetResult
- Endpoint: https://visual.volcengineapi.com

This wrapper adds:
- Global submit rate limit (default 65s)
- Backoff on 429
- Polling until done

Secrets are read from env only:
  JIMENG_ACCESS_KEY_ID
  JIMENG_SECRET_ACCESS_KEY

"""

import argparse
import base64
import datetime
import hashlib
import hmac
import json
import os
import time
import urllib.parse
from pathlib import Path

import requests


DEFAULT_ENDPOINT = "https://visual.volcengineapi.com"
DEFAULT_REGION = os.getenv("VOLC_REGION", "cn-north-1")
DEFAULT_SERVICE = "cv"
DEFAULT_VERSION = "2022-08-31"
REQ_KEY = "jimeng_t2i_v40"

STATE_DIR = Path.home() / ".openclaw" / "cache" / "jimeng4"
STATE_FILE = STATE_DIR / "state.json"


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _signing_key(secret_key: str, short_date: str, region: str, service: str) -> bytes:
    k_date = _hmac_sha256(secret_key.encode("utf-8"), short_date)
    k_region = hmac.new(k_date, region.encode("utf-8"), hashlib.sha256).digest()
    k_service = hmac.new(k_region, service.encode("utf-8"), hashlib.sha256).digest()
    k_signing = hmac.new(k_service, b"request", hashlib.sha256).digest()
    return k_signing


def _canonical_query(params: dict) -> str:
    items = []
    for k in sorted(params.keys()):
        items.append((k, str(params[k])))
    return urllib.parse.urlencode(items, quote_via=urllib.parse.quote, safe="-_.~")


def _canonical_headers(host: str, x_date: str, content_type: str, payload_hash: str) -> tuple[str, str]:
    headers = {
        "content-type": content_type,
        "host": host,
        "x-content-sha256": payload_hash,
        "x-date": x_date,
    }
    canonical = "".join([f"{k}:{headers[k].strip()}\n" for k in sorted(headers.keys())])
    signed_headers = ";".join(sorted(headers.keys()))
    return canonical, signed_headers


def _string_to_sign(x_date: str, credential_scope: str, canonical_request_hash: str) -> str:
    return "\n".join([
        "HMAC-SHA256",
        x_date,
        credential_scope,
        canonical_request_hash,
    ])


def _build_authorization(access_key: str, credential_scope: str, signed_headers: str, signature: str) -> str:
    return (
        f"HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )


def _signed_request(method: str, endpoint: str, action: str, version: str, body: dict,
                    access_key: str, secret_key: str,
                    region: str, service: str,
                    timeout: int = 60):
    url = endpoint.rstrip("/")
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc
    uri = parsed.path if parsed.path else "/"

    query_params = {"Action": action, "Version": version}
    canonical_query = _canonical_query(query_params)

    payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    payload_hash = _sha256_hex(payload)

    now = datetime.datetime.now(datetime.timezone.utc)
    x_date = now.strftime("%Y%m%dT%H%M%SZ")
    short_date = now.strftime("%Y%m%d")

    canonical_headers, signed_headers = _canonical_headers(host, x_date, "application/json", payload_hash)
    canonical_request = "\n".join([
        method.upper(),
        uri,
        canonical_query,
        canonical_headers,
        signed_headers,
        payload_hash,
    ])
    canonical_request_hash = _sha256_hex(canonical_request.encode("utf-8"))

    credential_scope = f"{short_date}/{region}/{service}/request"
    sts = _string_to_sign(x_date, credential_scope, canonical_request_hash)

    key = _signing_key(secret_key, short_date, region, service)
    signature = hmac.new(key, sts.encode("utf-8"), hashlib.sha256).hexdigest()

    authorization = _build_authorization(access_key, credential_scope, signed_headers, signature)

    headers = {
        "Content-Type": "application/json",
        "Host": host,
        "X-Date": x_date,
        "X-Content-Sha256": payload_hash,
        "Authorization": authorization,
    }

    full_url = f"{url}?{canonical_query}"
    return requests.request(method.upper(), full_url, headers=headers, data=payload, timeout=timeout)


def _load_state() -> dict:
    try:
        if STATE_FILE.exists():
            return json.loads(STATE_FILE.read_text("utf-8"))
    except Exception:
        return {}
    return {}


def _save_state(state: dict):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(STATE_FILE)


def _enforce_submit_interval(min_interval_s: float):
    state = _load_state()
    last = float(state.get("last_submit_ts", 0) or 0)
    now = time.time()
    wait = last + min_interval_s - now
    if wait > 0:
        time.sleep(wait)


def submit(prompt: str, scale: float, image_urls: list[str] | None, force_single: bool | None,
           min_submit_interval_s: float,
           region: str, service: str, version: str) -> str:
    access_key = os.getenv("JIMENG_ACCESS_KEY_ID")
    secret_key = os.getenv("JIMENG_SECRET_ACCESS_KEY")
    if not access_key or not secret_key:
        raise SystemExit("Missing env: JIMENG_ACCESS_KEY_ID / JIMENG_SECRET_ACCESS_KEY")

    _enforce_submit_interval(min_submit_interval_s)

    body = {"req_key": REQ_KEY, "prompt": prompt, "scale": scale}
    if image_urls:
        body["image_urls"] = image_urls
    if force_single is not None:
        body["force_single"] = bool(force_single)

    # retry on 429
    backoff = 70
    for attempt in range(6):
        resp = _signed_request(
            method="POST",
            endpoint=DEFAULT_ENDPOINT,
            action="CVSync2AsyncSubmitTask",
            version=version,
            body=body,
            access_key=access_key,
            secret_key=secret_key,
            region=region,
            service=service,
        )
        if resp.status_code == 429:
            time.sleep(backoff)
            backoff = min(int(backoff * 1.3), 180)
            continue
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 10000:
            raise RuntimeError(f"submit failed: {data}")
        task_id = data.get("data", {}).get("task_id")
        if not task_id:
            raise RuntimeError(f"submit missing task_id: {data}")

        # update state
        state = _load_state()
        state["last_submit_ts"] = time.time()
        _save_state(state)
        return str(task_id)

    raise RuntimeError("submit rate limited too long (429)")


def get_result(task_id: str, region: str, service: str, version: str) -> dict:
    access_key = os.getenv("JIMENG_ACCESS_KEY_ID")
    secret_key = os.getenv("JIMENG_SECRET_ACCESS_KEY")
    if not access_key or not secret_key:
        raise SystemExit("Missing env: JIMENG_ACCESS_KEY_ID / JIMENG_SECRET_ACCESS_KEY")

    body = {"req_key": REQ_KEY, "task_id": str(task_id)}

    resp = _signed_request(
        method="POST",
        endpoint=DEFAULT_ENDPOINT,
        action="CVSync2AsyncGetResult",
        version=version,
        body=body,
        access_key=access_key,
        secret_key=secret_key,
        region=region,
        service=service,
        timeout=60,
    )
    resp.raise_for_status()
    return resp.json()


def poll_until_done(task_id: str, poll_interval: float, timeout_s: float,
                    region: str, service: str, version: str) -> dict:
    t0 = time.time()
    while True:
        data = get_result(task_id, region, service, version)
        # data['data']['status'] expected
        status = (data.get("data") or {}).get("status")
        if status == "done":
            return data
        if status in ("failed", "error"):
            raise RuntimeError(f"task failed: {data}")
        if time.time() - t0 > timeout_s:
            raise TimeoutError(f"timeout waiting for done. last={data}")
        time.sleep(poll_interval)


def decode_and_save_png(data: dict, out_path: Path) -> Path:
    d = data.get("data") or {}
    b64_list = d.get("binary_data_base64") or []
    if not b64_list:
        raise RuntimeError(f"no binary_data_base64 in result: keys={list(d.keys())}")
    raw = base64.b64decode(b64_list[0])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(raw)
    return out_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--scale", type=float, default=0.5)
    ap.add_argument("--image-url", action="append", default=[])
    ap.add_argument("--force-single", action="store_true")
    ap.add_argument("--no-force-single", action="store_true")
    ap.add_argument("--out", default="./out/jimeng.png")

    ap.add_argument("--min-submit-interval", type=float, default=65.0)
    ap.add_argument("--poll-interval", type=float, default=0.6)
    ap.add_argument("--timeout", type=float, default=180.0)

    ap.add_argument("--region", default=DEFAULT_REGION)
    ap.add_argument("--service", default=DEFAULT_SERVICE)
    ap.add_argument("--version", default=DEFAULT_VERSION)

    args = ap.parse_args()

    force_single = None
    if args.force_single:
        force_single = True
    if args.no_force_single:
        force_single = False

    task_id = submit(
        prompt=args.prompt,
        scale=args.scale,
        image_urls=args.image_url or None,
        force_single=force_single,
        min_submit_interval_s=args.min_submit_interval,
        region=args.region,
        service=args.service,
        version=args.version,
    )

    data = poll_until_done(
        task_id,
        poll_interval=args.poll_interval,
        timeout_s=args.timeout,
        region=args.region,
        service=args.service,
        version=args.version,
    )

    out_path = decode_and_save_png(data, Path(args.out))

    # concise output for scripts/parsing
    print(json.dumps({"task_id": task_id, "out": str(out_path)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
