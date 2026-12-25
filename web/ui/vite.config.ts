import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// 开发期前端只跑在 5173，/api 全部代理到本地 FastAPI（127.0.0.1:8000）。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
  },
});
