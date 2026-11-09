# Polymer Atlas frontend

React + TypeScript + Vite frontend for the lab's real dataset API. The visual structure references Intern InkStone's scientific dataset catalog and detail page: ivory canvas, fixed left navigation, serif headings, filter chips, geometric scientific covers, dataset tabs and related sidebar.

## Build

```sh
npm ci
npm run build
```

Build output is `dist/`, served by the backend. Production API calls are same-origin. For local development, `npm run dev` proxies `/api` and `/mcp` to `http://127.0.0.1:8000`; adjust `vite.config.ts` if necessary. When the global npm cache is not writable, use `npm ci --cache .npm-cache`.

## Formatting

Use `npm run format` to format source and configuration files, or `npm run format:check` to verify formatting without writing. Prettier is pinned to an exact version for reproducible results. Generated assets, dependencies, browser verification artifacts and the lockfile are excluded.

## Routes and behavior

- `/dataset`: actual API statistics, category/tag/status filters, debounced search, sorting, featured datasets and paginated cards. Query state is encoded in the URL.
- `/dataset/:slug`: overview rendered as safe Markdown (raw HTML disabled), files with debounced search and pagination, actual downloads, bounded text/table preview, version history and MCP usage.
- `/connect`: remote MCP configuration and authorized client upload guidance. Credentials are never requested, stored, or embedded in the frontend.
- `/storage`: actual archived file/dataset totals and category/status distribution. It does not claim physical disk capacity.

All data comes from the backend; no placeholder dataset or synthetic metrics are shipped. Empty, loading and API error states are explicit. Unsupported binary formats are downloaded rather than executed. Preview modal supports Escape, initial focus, focus trapping and focus restoration. Responsive navigation uses a mobile drawer. Icons are SVG, and fonts use local serif/sans-serif fallbacks without a network font dependency.

The catalog fetches up to 100 real entries to derive featured selections and popular tags, matching the current 26-entry archive. The primary list remains server paginated. For substantially larger catalogs, add dedicated featured/tag facets to the backend contract.
