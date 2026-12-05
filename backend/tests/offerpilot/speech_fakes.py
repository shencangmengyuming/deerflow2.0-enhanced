"""Offline HTTP boundary shared by speech contract fixtures."""

from contextlib import asynccontextmanager


class StreamClient:
    @asynccontextmanager
    async def stream(self, method, url, **kwargs):
        assert method == "POST"
        response = await self.post(url, **kwargs)
        try:
            yield response
        finally:
            await response.aclose()
