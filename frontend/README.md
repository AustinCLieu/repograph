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
- `components/`: `ImportForm`, `GraphView` (graph, focus mode), `DetailsPanel`, `Sidebar`, `SearchPanel`, `AskPanel`.
- `lib/answer.ts`: parses Ask answers into text / inline code / citation parts (rendered as React text, never HTML).
- `lib/graph.ts`: pure helpers for focus mode (`neighborhood`, `focusLayout`) and keeping the selection in view (`panIntoView`).
- Tests live next to the code as `*.test.ts(x)`; config in `vitest.config.mts`.
