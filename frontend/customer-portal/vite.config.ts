/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true },
  preview: { port: 5173, strictPort: true },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/api/types/**', 'src/main.tsx', 'src/test/**', 'src/**/*.test.*', 'src/vite-env.d.ts'],
      reporter: ['text-summary', 'lcov'],
      thresholds: { lines: 70 },
    },
  },
});
