# RepoGraph frontend

Next.js (App Router) + TypeScript + React Flow + dagre.

```bash
cp .env.example .env.local   # set NEXT_PUBLIC_USE_MOCKS=true to run without the backend
npm install
npm run dev                  # http://localhost:3000
npm test                     # Vitest + React Testing Library
npm run lint
npm run build
```

- `lib/api.ts`: typed client for the backend API (keep in sync with `backend/app/schemas/`).
- `lib/mocks.ts`: fake backend used when `NEXT_PUBLIC_USE_MOCKS=true`. A repo name containing `fail` simulates a parse failure.
- `components/`: `ImportForm`, `GraphView`, `DetailsPanel`, `Sidebar`, `SearchPanel`.
- Tests live next to the code as `*.test.ts(x)`; config in `vitest.config.mts`.
