import httpx
import asyncio
import json

async def test():
    headers = {"Authorization": "Bearer 5cf419a4c7fb1c8585314b9f797bf77e7b10a705f32c91aac65b901559780e12"}
    base = "https://captain.sapimu.au/dramawave"
    async with httpx.AsyncClient(timeout=15) as client:
        # Drama Detail - full info
        r = await client.get(f"{base}/api/v1/dramas/quv2y2O9gA?lang=id-ID", headers=headers)
        data = r.json()
        info = data.get("data", {}).get("info", {})
        print("=== DRAMA INFO KEYS ===")
        print(list(info.keys()))
        for k in ["id", "name", "desc", "episode_count", "cover", "view_count", "follow_count", "finish_status"]:
            if k in info:
                print(f"  {k}: {str(info[k])[:150]}")
        print()

        # Play URL - full data
        r2 = await client.get(f"{base}/api/v1/dramas/quv2y2O9gA/play/1?lang=id-ID", headers=headers)
        data2 = r2.json()
        play = data2.get("data", {})
        print("=== PLAY DATA ===")
        for k in ["video_url", "m3u8_url", "external_audio_h264_m3u8", "duration"]:
            if k in play:
                print(f"  {k}: {str(play[k])[:200]}")
        subs = play.get("subtitle_list", [])
        print(f"\n  subtitle_list: {len(subs)} items")
        for s in subs[:3]:
            print(f"    lang={s.get('language')} | subtitle={s.get('subtitle','')[:80]} | display={s.get('display_name')}")
        # find id-ID
        id_sub = [s for s in subs if s.get("language") == "id-ID"]
        print(f"\n  id-ID subtitle found: {bool(id_sub)}")
        if id_sub:
            print(f"    {json.dumps(id_sub[0], indent=2)[:300]}")

asyncio.run(test())
