# FastAPI + WebSocket Uploads (Render-ready)

This repo deploys a single-file FastAPI app to Render with:
- JWT login (`/login`)
- ZIP upload (`/upload`) with server-side progress broadcasting
- WebSocket progress (`/ws/progress/{session_id}`)
- SQLite DB + `uploads/` stored on a Render persistent disk

## Local test

```bash
pip install -r app/requirements.txt
uvicorn app.main:app --reload
# http://127.0.0.1:8000/docs
```

## Deploy to Render

1. Push this folder to GitHub.
2. In Render → **New → Web Service** → connect your repo.
3. **Start Command**:
```
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```
4. **Environment Variables**:
   - `SECRET_KEY` = a long random string
   - `ACCESS_TOKEN_EXPIRE_MINUTES` = `60`
   - `DB_URL` = `sqlite:////opt/render/project/src/app/app.db`
   - `MAX_UPLOAD_BYTES` = `52428800` (optional; add to code if needed)

5. **Add a Disk** (in the service settings):
   - Name: `data`
   - Mount Path: `/opt/render/project/src/app`

This makes both `app.db` and the `uploads/` directory persist across deploys.

### Endpoints

- `POST /login` (x-www-form-urlencoded: `username`, `password`) → returns `{ access_token }`
- `POST /upload` (multipart: `session_id`, `file`) with `Authorization: Bearer <token>`
- `GET /uploads` (auth required) → list user uploads
- `WS /ws/progress/{session_id}` → JSON progress updates

### Unity base URL
Point to your Render URL, e.g.:
```
https://your-service.onrender.com
```
The client can auto-convert to `wss://` for WebSockets.
