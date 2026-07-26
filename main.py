import os
import re
import json
from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import yt_dlp

app = FastAPI()

# Allow all origins (your mobile app will call this)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Simple in-memory rate limiting (optional, prevents abuse)
from datetime import datetime, timedelta
import collections

request_log = collections.defaultdict(list)

def is_rate_limited(ip: str, max_requests: int = 30, window_seconds: int = 60):
    now = datetime.now()
    # Clean old entries
    request_log[ip] = [t for t in request_log[ip] if now - t < timedelta(seconds=window_seconds)]
    if len(request_log[ip]) >= max_requests:
        return True
    request_log[ip].append(now)
    return False

@app.get("/extract")
async def extract_video(url: str = Query(...), quality: str = Query("best")):
    """
    Extracts direct video CDN URL from any supported platform.
    Returns JSON — no video stored on server, minimal bandwidth usage.
    """
    client_ip = "unknown"
    # Try to get client IP from headers (behind Render's proxy)
    forwarded = os.environ.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        client_ip = forwarded.split(",")[0].strip()

    if is_rate_limited(client_ip):
        raise HTTPException(status_code=429, detail="Too many requests. Slow down.")

    if not url or not re.match(r'https?://', url):
        raise HTTPException(status_code=400, detail="Invalid URL. Must start with http:// or https://")

    try:
        # Step 1: Extract metadata (title, thumbnail, duration) without downloading
        with yt_dlp.YoutubeDL({
            'quiet': True,
            'no_warnings': True,
            'skip_download': True,
        }) as ydl:
            info = ydl.extract_info(url, download=False)
            
            title = info.get("title", "video")
            thumbnail = info.get("thumbnail", "")
            duration = info.get("duration", 0)
            platform = info.get("extractor", "unknown").split(":")[0] if ":" in info.get("extractor", "") else info.get("extractor", "unknown")

        # Step 2: Get the direct video URL without downloading
        with yt_dlp.YoutubeDL({
            'quiet': True,
            'no_warnings': True,
            'format': quality,
            'get_url': True,  # This is the magic flag - just returns the URL
        }) as ydl:
            # yt-dlp's get_url doesn't work as expected via API, so we use a workaround
            pass

        # Workaround: Use yt-dlp with simulate to get the URL
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'format': quality,
            'simulate': True,  # Don't download anything
            'print_json': True,  # Print info as JSON
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info_full = ydl.extract_info(url, download=False)
            
        # Find the best URL from the formats
        video_url = None
        formats = info_full.get("formats", [])
        
        if formats:
            # Try to find the requested quality first
            target_height = 0
            quality_match = re.search(r'height<=(\d+)', quality)
            if quality_match:
                target_height = int(quality_match.group(1))
            
            # Sort by height descending, pick best match
            sorted_formats = sorted(
                [f for f in formats if f.get("url") and f.get("height")],
                key=lambda f: f.get("height", 0),
                reverse=True
            )
            
            for f in sorted_formats:
                if target_height > 0 and f.get("height", 0) <= target_height:
                    video_url = f["url"]
                    break
                elif target_height == 0:
                    video_url = f["url"]
                    break
            
            # Fallback: any format with a URL
            if not video_url:
                for f in formats:
                    if f.get("url"):
                        video_url = f["url"]
                        break
        
        # Last resort: the info itself might have a URL
        if not video_url:
            video_url = info_full.get("url", "")
        
        if not video_url:
            raise HTTPException(status_code=500, detail="Could not extract video URL")

        return JSONResponse({
            "success": True,
            "title": title,
            "thumbnail": thumbnail,
            "duration": duration,
            "platform": platform,
            "video_url": video_url,
            "quality": quality,
        })

    except yt_dlp.utils.DownloadError as e:
        error_msg = str(e)
        if "HTTP Error 403" in error_msg:
            raise HTTPException(status_code=403, detail=f"Access blocked by {url.split('/')[2]}. The platform may have blocked this request.")
        raise HTTPException(status_code=400, detail=f"Download error: {error_msg}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error: {str(e)}")

@app.get("/")
async def root():
    return {
        "message": "Social Media Video URL Extractor API",
        "usage": "GET /extract?url=<VIDEO_URL>&quality=best[height<=1080]",
        "platforms": "TikTok, Instagram, Facebook, Twitter, YouTube, and 1000+ more",
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
