"""Download sample videos from Pexels. Needs a free API key in PEXELS_API_KEY."""
import os

import requests

headers = {"Authorization": os.environ["PEXELS_API_KEY"]}
url = "https://api.pexels.com/videos/search?query=city&per_page=10"

response = requests.get(url, headers=headers, timeout=30)
response.raise_for_status()

os.makedirs("videos", exist_ok=True)
for i, video in enumerate(response.json()["videos"]):
    download = requests.get(video["video_files"][0]["link"], timeout=120)
    download.raise_for_status()
    with open(f"videos/video_{i}.mp4", "wb") as f:
        f.write(download.content)

print("Downloaded videos")
