"""
instagram_handler.py — Instagram Graph API + Cloudinary integration.

Publishing flow for a single image:
  1. upload_images_to_cloudinary(image_bytes_list) → [url1, ...]
  2. For one image:   _create_image_container(url, caption) → creation_id
                      _publish_container(creation_id) → ig_post_id
  3. For carousel:    _create_image_container(url, None) per slide → [child_id, ...]
                      _create_carousel_container([child_ids], caption) → creation_id
                      _publish_container(creation_id) → ig_post_id
"""
import logging
import time
from typing import Optional

import cloudinary
import cloudinary.uploader
import requests
from config import GRAPH_API_BASE

log = logging.getLogger(__name__)


class InstagramHandler:
    API_BASE = GRAPH_API_BASE

    def __init__(
        self,
        ig_business_account_id: str,
        access_token: str,
        cloudinary_cloud_name: str,
        cloudinary_api_key: str,
        cloudinary_api_secret: str,
    ):
        log.info(f"[instagram] Initialising InstagramHandler")
        log.info(f"[instagram]   ig_business_account_id = {ig_business_account_id}")
        log.info(f"[instagram]   access_token            = {access_token[:15]}...{access_token[-6:]} (len={len(access_token)})")
        log.info(f"[instagram]   cloudinary_cloud_name   = {cloudinary_cloud_name}")
        log.info(f"[instagram]   cloudinary_api_key      = {cloudinary_api_key[:6]}... (len={len(cloudinary_api_key)})")
        log.info(f"[instagram]   cloudinary_api_secret   = {'*' * min(len(cloudinary_api_secret), 8)} (len={len(cloudinary_api_secret)})")

        self.ig_id        = ig_business_account_id
        self.access_token = access_token
        cloudinary.config(
            cloud_name=cloudinary_cloud_name,
            api_key=cloudinary_api_key,
            api_secret=cloudinary_api_secret,
            secure=True,
        )
        log.info(f"[instagram] ✅ InstagramHandler ready")

    # ------------------------------------------------------------------
    # Cloudinary
    # ------------------------------------------------------------------

    def upload_images_to_cloudinary(
        self, images_bytes: list[bytes], base_public_id: str
    ) -> list[str]:
        """Upload one or more JPEG images to Cloudinary.
        Returns list of secure_url strings in the same order."""
        log.info(f"[instagram] === upload_images_to_cloudinary ===")
        log.info(f"[instagram] base_public_id = {base_public_id}")
        log.info(f"[instagram] uploading {len(images_bytes)} image(s)")

        urls = []
        for i, data in enumerate(images_bytes):
            pid = base_public_id if len(images_bytes) == 1 else f"{base_public_id}_slide{i+1}"
            size_kb = len(data) // 1024
            log.info(f"[instagram]   uploading slide {i+1}/{len(images_bytes)}: "
                  f"public_id={pid}, size={size_kb} KB")
            try:
                result = cloudinary.uploader.upload(
                    data,
                    public_id=pid,
                    overwrite=True,
                    resource_type='image',
                    format='jpg',
                )
                url = result['secure_url']
                urls.append(url)
                log.info(f"[instagram]   ✅ slide {i+1} uploaded → {url}")
                log.info(f"[instagram]      width={result.get('width')}, height={result.get('height')}, "
                      f"bytes={result.get('bytes')}, format={result.get('format')}")
            except Exception as e:
                log.error(f"[instagram]   ❌ Cloudinary upload failed for slide {i+1}: {e}")
                raise

        log.info(f"[instagram] all {len(urls)} image(s) uploaded")
        return urls

    def delete_from_cloudinary(self, base_public_id: str, count: int = 1):
        """Delete uploaded images from Cloudinary after successful IG publish."""
        log.info(f"[instagram] deleting {count} Cloudinary asset(s) with base_id={base_public_id}")
        for i in range(count):
            pid = base_public_id if count == 1 else f"{base_public_id}_slide{i+1}"
            try:
                result = cloudinary.uploader.destroy(pid, resource_type='image')
                log.info(f"[instagram]   deleted {pid} → result={result}")
            except Exception as e:
                log.error(f"[instagram]   ⚠️  delete failed for {pid}: {e}")

    # ------------------------------------------------------------------
    # Instagram Graph API
    # ------------------------------------------------------------------

    def _post(self, path: str, data: dict) -> dict:
        url      = f"{self.API_BASE}/{path}"
        safe_data = {k: (v[:30] + '...' if isinstance(v, str) and len(v) > 30 else v)
                     for k, v in data.items() if k != 'access_token'}
        log.info(f"[instagram] POST {url}")
        log.info(f"[instagram]   payload (no token): {safe_data}")

        full_data = {**data, 'access_token': self.access_token}
        try:
            resp = requests.post(url, data=full_data, timeout=30)
        except Exception as e:
            log.error(f"[instagram] ❌ request exception: {e}")
            raise

        log.info(f"[instagram]   HTTP {resp.status_code}")
        body = resp.json()
        log.info(f"[instagram]   response body: {body}")

        if resp.status_code != 200 or 'error' in body:
            raise Exception(f"IG API error on POST {path}: {body}")
        return body

    def _get(self, path: str, params: dict = None) -> dict:
        url    = f"{self.API_BASE}/{path}"
        safe_p = {k: v for k, v in (params or {}).items() if k != 'access_token'}
        log.info(f"[instagram] GET {url} params={safe_p}")

        full_params = {**(params or {}), 'access_token': self.access_token}
        try:
            resp = requests.get(url, params=full_params, timeout=10)
        except Exception as e:
            log.error(f"[instagram] ❌ request exception: {e}")
            raise

        log.info(f"[instagram]   HTTP {resp.status_code}")
        body = resp.json()
        log.info(f"[instagram]   response body: {body}")

        if resp.status_code != 200 or 'error' in body:
            raise Exception(f"IG API error on GET {path}: {body}")
        return body

    def _create_image_container(self, image_url: str,
                                caption: Optional[str],
                                is_carousel_item: bool = False) -> str:
        """Create a single-image media container. Returns creation_id."""
        log.info(f"[instagram] _create_image_container(is_carousel_item={is_carousel_item})")
        log.info(f"[instagram]   image_url = {image_url}")
        if caption:
            log.info(f"[instagram]   caption ({len(caption)} chars) = {caption[:80]}...")

        data: dict = {'image_url': image_url}
        if is_carousel_item:
            data['is_carousel_item'] = 'true'
        elif caption is not None:
            data['caption'] = caption

        body = self._post(f"{self.ig_id}/media", data)
        creation_id = body['id']
        log.info(f"[instagram] ✅ container created: {creation_id}")
        return creation_id

    def _create_carousel_container(self, child_ids: list[str], caption: str) -> str:
        """Create the carousel container that wraps child image containers."""
        log.info(f"[instagram] _create_carousel_container({len(child_ids)} children)")
        log.info(f"[instagram]   child_ids = {child_ids}")
        log.info(f"[instagram]   caption ({len(caption)} chars) = {caption[:80]}...")

        body = self._post(f"{self.ig_id}/media", {
            'media_type': 'CAROUSEL',
            'children':   ','.join(child_ids),
            'caption':    caption,
        })
        creation_id = body['id']
        log.info(f"[instagram] ✅ carousel container created: {creation_id}")
        return creation_id

    # Error subcode Meta returns while a media container is still processing
    # ("המדיה לא מוכנה לפרסום, יש להמתין רגע" / "Media ID is not available").
    _MEDIA_NOT_READY_SUBCODE = 2207027

    def _wait_for_container_ready(self, creation_id: str,
                                   max_wait_seconds: int = 60,
                                   poll_interval: int = 3) -> None:
        """Poll a media container's status_code until FINISHED. Raises on ERROR
        or timeout. Best-effort: swallows lookup errors and just proceeds,
        since _publish_container has its own retry for the not-ready case."""
        waited = 0
        while waited <= max_wait_seconds:
            try:
                body = self._get(creation_id, {'fields': 'status_code'})
            except Exception as e:
                log.error(f"[instagram]   status check failed for {creation_id}, proceeding anyway: {e}")
                return
            status = body.get('status_code')
            log.info(f"[instagram]   container {creation_id} status_code={status} (waited {waited}s)")
            if status == 'FINISHED':
                return
            if status == 'ERROR':
                raise Exception(f"IG media container {creation_id} failed processing (status_code=ERROR)")
            time.sleep(poll_interval)
            waited += poll_interval
        log.warning(f"[instagram]   ⚠️ container {creation_id} still not FINISHED after {max_wait_seconds}s, trying publish anyway")

    def _publish_container(self, creation_id: str,
                            max_retries: int = 4,
                            retry_delay: int = 5) -> str:
        """Publish a media container. Returns the live IG post ID.
        Retries with backoff if Instagram reports the media isn't ready yet
        (error_subcode 2207027) — this is transient and normally resolves
        within a few seconds."""
        log.info(f"[instagram] _publish_container(creation_id={creation_id})")

        self._wait_for_container_ready(creation_id)

        attempt = 0
        while True:
            attempt += 1
            try:
                body = self._post(f"{self.ig_id}/media_publish", {
                    'creation_id': creation_id,
                })
                ig_post_id = body['id']
                log.info(f"[instagram] ✅ published! ig_post_id = {ig_post_id}")
                return ig_post_id
            except Exception as e:
                not_ready = str(self._MEDIA_NOT_READY_SUBCODE) in str(e)
                if not_ready and attempt <= max_retries:
                    wait = retry_delay * attempt
                    log.info(f"[instagram]   media not ready (attempt {attempt}/{max_retries}), "
                          f"retrying in {wait}s...")
                    time.sleep(wait)
                    continue
                raise

    # ------------------------------------------------------------------
    # High-level publish
    # ------------------------------------------------------------------

    def publish_post(
        self,
        images_bytes: list[bytes],
        caption: str,
        base_public_id: str,
    ) -> dict:
        """
        Full publish flow:
          1. Upload images to Cloudinary.
          2. Create IG container(s) and publish.
          3. Delete from Cloudinary after success.
        Returns {'ig_post_id': str, 'slides': int}.
        """
        log.info(f"[instagram] ========== publish_post ==========")
        log.info(f"[instagram] ig_id          = {self.ig_id}")
        log.info(f"[instagram] base_public_id = {base_public_id}")
        log.info(f"[instagram] slides count   = {len(images_bytes)}")
        log.info(f"[instagram] caption length = {len(caption)} chars")
        log.info(f"[instagram] caption preview: {caption[:120]}...")

        n = len(images_bytes)

        # Step 1: Cloudinary upload
        log.info(f"[instagram] STEP 1: Upload to Cloudinary")
        urls = self.upload_images_to_cloudinary(images_bytes, base_public_id)

        # Step 2: IG API
        if n == 1:
            log.info(f"[instagram] STEP 2a: Single-image publish")
            creation_id = self._create_image_container(urls[0], caption)
        else:
            log.info(f"[instagram] STEP 2a: Carousel — creating {n} child containers")
            child_ids = []
            for idx, url in enumerate(urls):
                log.info(f"[instagram]   child {idx+1}/{n}: {url}")
                cid = self._create_image_container(url, caption=None, is_carousel_item=True)
                child_ids.append(cid)
                log.info(f"[instagram]   child {idx+1} id = {cid}")
            log.info(f"[instagram] STEP 2b: Creating carousel container")
            creation_id = self._create_carousel_container(child_ids, caption)

        log.info(f"[instagram] STEP 3: Publishing container {creation_id}")
        ig_post_id = self._publish_container(creation_id)

        log.info(f"[instagram] STEP 4: Cleanup Cloudinary")
        self.delete_from_cloudinary(base_public_id, count=n)

        result = {'ig_post_id': ig_post_id, 'slides': n}
        log.info(f"[instagram] ✅ publish_post complete: {result}")
        log.info(f"[instagram] ==========================================")
        return result

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------

    def was_recently_posted(self, label, limit: int = 25) -> bool:
        """Return True if a recent Instagram post already has this caption label
        (its caption's first line equals `label`, e.g. '#15482' or 'אינסטוש#5').
        Used to avoid duplicates: Instagram sometimes creates a post even when the
        publish call returns an error, so we verify before (re)publishing. On any
        error returns False."""
        try:
            body = self._get(f"{self.ig_id}/media", {'fields': 'caption', 'limit': limit})
            target = str(label).strip()
            for m in body.get('data', []):
                cap = (m.get('caption') or '').strip()
                if cap.split('\n', 1)[0].strip() == target:
                    return True
        except Exception as e:
            log.error(f"[instagram] was_recently_posted check failed: {e}")
        return False

    def test_connection(self) -> bool:
        """Return True if the IG Business Account ID is reachable."""
        log.info(f"[instagram] test_connection() for ig_id={self.ig_id}")
        try:
            data = self._get(self.ig_id, {'fields': 'id,name,username'})
            log.info(f"[instagram] ✅ connection OK: {data}")
            return True
        except Exception as e:
            log.error(f"[instagram] ❌ connection failed: {e}")
            return False
