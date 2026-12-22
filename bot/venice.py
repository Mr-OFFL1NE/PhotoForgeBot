import asyncio, base64, logging
import httpx
import time
from email.utils import parsedate_to_datetime


def retry_delay(value: str) -> float:
    try:
        delay = float(value)
    except ValueError:
        try:
            delay = parsedate_to_datetime(value).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError):
            return 1
    return min(120, max(0, delay))


class EditError(Exception):
    """Edit failed or response is unusable."""


async def edit(
    client: httpx.AsyncClient,
    gate: asyncio.Semaphore,
    key: str,
    image: bytes,
    prompt: str,
) -> bytes:
    async with gate:
        for i, model in enumerate(
            ("qwen-edit-uncensored", "firered-image-edit", "firered-image-edit")
        ):
            try:
                response = await client.post(
                    "https://api.venice.ai/api/v1/image/edit",
                    timeout=httpx.Timeout(connect=10, read=110, write=30, pool=10),
                    headers={"Authorization": "Bearer " + key},
                    files={"image": ("image.jpg", image, "image/jpeg")},
                    data={
                        "prompt": prompt,
                        "model": model,
                        "safe_mode": "false",
                        "hide_watermark": "true",
                        "output_format": "jpeg",
                    },
                )
                if not i and (
                    response.status_code in (422, 429) or response.is_server_error
                ):
                    continue
                if i == 1 and response.status_code == 429:
                    await asyncio.sleep(
                        retry_delay(response.headers.get("Retry-After", "1"))
                    )
                    continue
                response.raise_for_status()
                body = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise EditError from exc
            try:
                images = body["images"]
                if not isinstance(images, list) or not isinstance(images[0], str):
                    raise TypeError
                result = base64.b64decode(images[0], validate=True)
                if not result:
                    raise ValueError
                return result
            except (ValueError, TypeError, IndexError, KeyError):
                logging.debug("Unexpected Venice JSON %r", body)
                raise EditError from None
    raise EditError
