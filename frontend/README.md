# JobRadar AI frontend

React 19 + TypeScript + Vite + Tailwind CSS v4 + TanStack Query + React Router.

```bash
npm install
npm run dev        # http://127.0.0.1:5173, proxies /api (incl. SSE) to http://127.0.0.1:8000
npm run build      # type-checks, then writes dist/ (served by the FastAPI backend at /)
npm run typecheck
npm test           # Vitest component/unit tests
npm run test:e2e   # Playwright: starts the real backend on a fresh temp DB (port 8010); run `npm run build` first
```

Layout: `src/pages` (one per screen), `src/components` (shared UI), `src/features` (feed filters, job import),
`src/hooks` (candidate selection, live SSE stream), `src/services` (typed API client, formatting), `src/types`.
Set `SCREENSHOT_DIR` to choose where e2e screenshots go.
