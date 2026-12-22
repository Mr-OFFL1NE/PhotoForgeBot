import asyncio, base64, logging
import httpx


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
        for i, model in enumerate(("qwen-edit-uncensored", "firered-image-edit")):
            try:
                response = await client.post(
                    "https://api.venice.ai/api/v1/image/edit",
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
                if not i and (response.status_code in (422, 429) or response.is_server_error):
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
