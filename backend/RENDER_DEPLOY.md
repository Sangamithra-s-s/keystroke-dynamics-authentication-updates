# Render + Supabase deployment settings

Render service root directory: `backend`
Build command: `pip install -r requirements.txt`
Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`

Set these environment variables in Render (never commit their values):
- `DATABASE_URL`: Supabase **Session Pooler** PostgreSQL URI (use the URI copied from Supabase; do not include surrounding quotes).
- `KD_JWT_SECRET`: a newly generated random secret of at least 32 characters.
- `KD_ADMIN_USER`: desired admin username (for example `admin`).
- `KD_ADMIN_PASSWORD`: a strong, unique admin password; do not use `admin12345`.
- `KD_CORS_ORIGINS`: the exact deployed frontend origin, e.g. `https://your-site.vercel.app` (no trailing slash). During frontend setup, add localhost origins only if local development is still needed.

The backend continues to use SQLite when `DATABASE_URL` is absent, so the existing local tests can run with their temporary `KD_DB` file. In deployment, PostgreSQL is used. Model files are a local cache; the project rebuilds a missing model from stored feature windows.
