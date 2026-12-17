# Transmute Frontend

React + TypeScript + Vite + Tailwind CSS frontend for Transmute file conversion service.

## Development

Use Node.js 26 to match CI and the Docker build. The Vite plugin for Tailwind CSS 4
reads the theme definitions and source paths from `src/index.css`.

Install dependencies:
```bash
npm install
```

Run development server:
```bash
npm run dev
```

## Build

Build for production:
```bash
npm run build
```

This will generate static files in the `dist/` directory that can be served by FastAPI.

## Preview Production Build

```bash
npm run preview
```

## Lint

```bash
npm run lint
```
