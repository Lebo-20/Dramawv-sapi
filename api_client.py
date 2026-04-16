import httpx
import logging
import config

logger = logging.getLogger(__name__)

class DramawaveAPI:
    def __init__(self):
        self.base_url = config.DRAMAWAVE_BASE_URL
        self.headers = {
            "Authorization": f"Bearer {config.DRAMAWAVE_TOKEN}",
            "Accept": "application/json"
        }

    async def _get(self, endpoint, params=None):
        async with httpx.AsyncClient(timeout=30) as client:
            try:
                response = await client.get(f"{self.base_url}{endpoint}", params=params, headers=self.headers)
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"API Request failed: {endpoint} | Error: {e}")
                return None

    async def get_feed(self, tab="popular", page=1, lang="id-ID"):
        return await self._get(f"/api/v1/feed/{tab}", params={"page": page, "lang": lang})

    async def search(self, query, lang="id-ID"):
        return await self._get("/api/v1/search", params={"q": query, "lang": lang})

    async def get_hot_search(self, lang="id-ID"):
        return await self._get("/api/v1/search/hot", params={"lang": lang})

    async def get_drama_detail(self, drama_id, lang="id-ID"):
        return await self._get(f"/api/v1/dramas/{drama_id}", params={"lang": lang})

    async def get_play_url(self, drama_id, episode, lang="id-ID"):
        return await self._get(f"/api/v1/dramas/{drama_id}/play/{episode}", params={"lang": lang})

    async def get_languages(self):
        return await self._get("/api/v1/languages")
