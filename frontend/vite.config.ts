import { defineConfig } from 'vite'

const local = {
  host: '127.0.0.1',
  strictPort: true,
  cors: false,
  proxy: { '/api': { target: 'http://127.0.0.1:8000', rewrite: (path: string) => path.slice(4) } },
}
export default defineConfig({ server: local, preview: local })
