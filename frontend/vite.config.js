import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5175,
    proxy: {
      '/api': 'http://192.168.1.6:8095',
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
})
