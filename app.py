"""Server Komik & Musik.

Jalankan:   python app.py            (scraper asli)
            MOCK=1 python app.py     (data demo tanpa internet)
"""
from __future__ import annotations

import os
import random
import secrets
from pathlib import Path

import requests as _rq
from flask import Flask, Response, jsonify, request, send_from_directory, stream_with_context

MOCK = os.getenv("MOCK") == "1"
ROOT = Path(__file__).resolve().parent

app = Flask(__name__, static_folder=str(ROOT / "static"), static_url_path="")
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0  # selalu ambil CSS/JS terbaru
app.json.ensure_ascii = False

if MOCK:
    from scrapers import mock
else:
    from scrapers import komiku, music

if MOCK:  # music.py butuh ytscrape; di mode demo cukup daftar kategori
    CATS = [
        {"id": "pop", "title": "Pop", "query": "pop", "color": "#e91e63"},
        {"id": "lofi", "title": "Lo-fi", "query": "lofi", "color": "#7e57c2"},
        {"id": "rock", "title": "Rock", "query": "rock", "color": "#8d6e63"},
        {"id": "edm", "title": "EDM", "query": "edm", "color": "#00e5ff"},
        {"id": "jazz", "title": "Jazz", "query": "jazz", "color": "#ffa726"},
        {"id": "indie", "title": "Indie", "query": "indie", "color": "#78909c"},
        {"id": "anime", "title": "Anime", "query": "anime", "color": "#29b6f6"},
    ]


def ok(data, **extra):
    resp = jsonify({"data": data, **extra})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def fail(err: Exception, code: int = 502):
    app.logger.error("API error: %r", err)
    return jsonify({"error": str(err) or err.__class__.__name__}), code


def seed() -> str:
    return request.args.get("seed") or secrets.token_hex(4)


# ------------------------------------------------------------------ halaman
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/health")
def health():
    return ok({"mock": MOCK})


# -------------------------------------------------------------------- komik
@app.get("/api/comics/home")
def comics_home():
    page = max(1, request.args.get("page", 1, type=int))
    genre = request.args.get("genre") or None
    try:
        if MOCK:
            return ok(mock.comics(seed()))
        return ok(komiku.home(page, genre, seed()))
    except Exception as e:  # noqa: BLE001
        return fail(e)


@app.get("/api/comics/search")
def comics_search():
    q = (request.args.get("q") or "").strip()
    if not q:
        return ok([])
    try:
        if MOCK:
            return ok([c for c in mock.comics("s", 60) if q.lower() in c["title"].lower()])
        return ok(komiku.search(q, request.args.get("page", 1, type=int)))
    except Exception as e:  # noqa: BLE001
        return fail(e)


@app.get("/api/comics/genres")
def comics_genres():
    return ok(mock_genres() if MOCK else komiku.GENRES)


def mock_genres():
    return ["action", "fantasy", "romance", "comedy", "isekai", "drama", "horror"]


@app.get("/api/comics/detail/<param>")
def comics_detail(param):
    try:
        return ok(mock.detail(param) if MOCK else komiku.detail(param, request.args.get('u'), request.args.get('t')))
    except Exception as e:  # noqa: BLE001
        return fail(e)


@app.get("/api/comics/chapter/<path:param>")
def comics_chapter(param):
    try:
        return ok(mock.chapter(param) if MOCK else komiku.chapter_images(param))
    except Exception as e:  # noqa: BLE001
        return fail(e)


@app.get("/api/img")
def img_proxy():
    """Proxy gambar komik (situs sumber memblokir hotlink tanpa Referer)."""
    url = request.args.get("url", "")
    if MOCK or not komiku.image_allowed(url):
        return ("", 400)
    try:
        body, ctype = komiku.fetch_image(url)
    except Exception as e:  # noqa: BLE001
        app.logger.warning("img proxy gagal %s: %r", url, e)
        return ("", 502)
    return Response(body, content_type=ctype, headers={"Cache-Control": "public, max-age=604800"})


# -------------------------------------------------------------------- musik
def _region() -> str:
    r = (request.args.get("region", "ID") or "ID")[:2].upper()
    return r if r.isalpha() else "ID"


@app.get("/api/music/home")
def music_home():
    try:
        if MOCK:
            return ok(mock.shelves(CATS, seed()))
        return ok(music.home(_region(), "id", seed()))
    except Exception as e:  # noqa: BLE001
        return fail(e)


@app.get("/api/music/categories")
def music_categories():
    return ok(CATS if MOCK else music.categories())


@app.get("/api/music/search")
def music_search():
    q = (request.args.get("q") or "").strip()
    if not q:
        return ok([])
    limit = min(request.args.get("limit", 30, type=int), 50)
    offset = max(request.args.get("offset", 0, type=int), 0)
    try:
        if MOCK:
            return ok(mock.tracks(f"{q}{offset}", limit))
        return ok(music.search(q, limit, offset, _region()))
    except Exception as e:  # noqa: BLE001
        return fail(e)


@app.get("/api/music/audio/<vid>")
def music_audio(vid):
    """Cek apakah audio tersedia (dipakai UI untuk menampilkan alasan error yang jelas)."""
    try:
        i = music.audio_info(vid)
        return ok({"mime": i["mime"], "bitrate": i["bitrate"], "length": i["length"]})
    except Exception as e:  # noqa: BLE001
        return fail(e, getattr(e, "code", 502))


@app.get("/api/music/stream/<vid>")
def music_stream(vid):
    """Alirkan audio googlevideo ke browser (mendukung Range/seek)."""
    if MOCK:
        return ("", 404)
    try:
        up = music.open_stream(vid, request.headers.get("Range"))
    except Exception as e:  # noqa: BLE001
        app.logger.warning("stream %s gagal: %r", vid, e)
        return jsonify({"error": str(e)}), getattr(e, "code", 502)
    h = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    for k in ("Content-Type", "Content-Length", "Content-Range"):
        if up.headers.get(k):
            h[k] = up.headers[k]

    def gen():
        try:
            for chunk in up.iter_content(64 * 1024):
                yield chunk
        except (_rq.RequestException, GeneratorExit):
            pass
        finally:
            up.close()

    return Response(stream_with_context(gen()), status=up.status_code, headers=h)


# --------------------------------------------------------------- aset demo
if MOCK:

    @app.get("/mock/cover/<int:i>.svg")
    def mock_cover(i):
        return Response(mock.cover_svg(i), mimetype="image/svg+xml")

    @app.get("/mock/ad.svg")
    def mock_ad():
        return Response(mock.ad_svg(), mimetype="image/svg+xml")

    @app.get("/mock/page/<path:param>/<int:k>.svg")
    def mock_page(param, k):
        return Response(mock.page_svg(param, k), mimetype="image/svg+xml")


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    print(f"\n  Komik & Musik berjalan di http://localhost:{port}  (mock={MOCK})\n")
    app.run(host=os.getenv("HOST", "0.0.0.0"), port=port, debug=False, threaded=True)
