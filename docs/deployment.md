# Production deployment

## Render

Create a Blueprint from the repository root. `render.yaml` creates `reposcope-api`
and `reposcope-worker` from `main`. Enter these values as Render secrets rather
than committing them: `DATABASE_URL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, and
`CORS_ORIGINS`.

Set `CORS_ORIGINS` to the final Vercel URL, for example
`https://reposcope.vercel.app`. The API runs migrations before each deploy and
serves `/api/health`. The worker must use the same database and Gemini key as
the API so it can publish repository indexes.

## Vercel

Import the same repository as a separate Vercel project. Set the project root to
`frontend`, keep the Vite preset, and use `npm run build` with output directory
`dist`. `frontend/vercel.json` proxies `/api/*` to
`https://reposcope-api.onrender.com`; if the Render service has a different
name, update that destination before deploying. Add the final Vercel URL to
Render's `CORS_ORIGINS`, then redeploy the API.

## Smoke checks

1. Open `https://<render-api>/api/health` and expect `{"status":"ok",...}`.
2. Open the Vercel site and register a public GitHub repository.
3. Confirm the worker changes the ingestion job to `succeeded` and publishes a
   snapshot.
4. Verify search, Q&A, PR impact, and recommendations from the UI.
