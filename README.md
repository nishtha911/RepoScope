# RepoScope
### A graph-powered developer tool that ingests a GitHub repository, builds a typed code graph, and uses it for PR impact analysis, evidence-cited Q&amp;A, and ranked recommendations on what to work on next.

<div align="center">
  <img width="600" alt="image" src="https://github.com/user-attachments/assets/43806b3f-7a71-4557-8916-7ee9b7eb6bd9" />
</div>

##  How to Run
## Local development (Windows)

From the RepoScope root, run:

```powershell
.\start-dev.ps1
```

The launcher starts the API, the Vite frontend, and a persistent indexing worker. On first run, enter the Neon hostname when prompted. Use the hostname only—not the full database connection string. Keep the launcher and its server windows running while you use the app.

Open `http://localhost:5173`. The API listens on `http://127.0.0.1:8000`. Vite proxies `/api` requests to the local API, so leave `VITE_API_BASE_URL` unset or set it to `/api` for local development.

### Register and search a repository

1. Click **Register Repo** and enter a public GitHub repository’s root URL, such as `https://github.com/owner/repo`. Don’t include `/tree/main`.
2. Registration queues an indexing job. Wait for the worker to report `succeeded` with a non-null `published` result.
3. Select the repository in the picker and search for a known Python function or class.

The current worker indexes Python definitions only. JavaScript and other non-Python source files are not searchable yet. Live indexing requires available Gemini embedding quota, even if you plan to use lexical search afterward.

### Troubleshooting

If the page says **SERVER UNREACHABLE** or **Repositories unavailable**, run these checks in a separate PowerShell window:

```powershell
curl.exe -i http://127.0.0.1:8000/api/health
curl.exe -i http://localhost:5173/api/health
curl.exe -i http://localhost:5173/api/repos
```

- If port `8000` returns JSON but port `5173` returns HTML for `/api/health`, check the `/api` proxy in `frontend/vite.config.ts` and restart Vite.
- If health works but `/api/repos` fails, check the API terminal for the request error.
- If an indexing job reports `EmbeddingQuotaError`, check the Gemini project’s embedding quota before retrying.
- If a job has exhausted its attempts, restarting the worker or submitting the same URL again won’t retry it. Fix the underlying error, then explicitly requeue the existing job.

Keep API keys, database connection strings, and machine-local settings out of Git.
