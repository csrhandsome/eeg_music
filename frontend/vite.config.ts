import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

const hybridTarget = process.env.HYBRID_SERVER_TARGET || 'http://100.108.156.46:8766'

const hybridProxy = {
  '/health': {
    target: hybridTarget,
    changeOrigin: true,
  },
  '/hybrid_mrt': {
    target: hybridTarget,
    ws: true,
    changeOrigin: true,
  },
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    tailwindcss(),
    react({
      babel: {
        plugins: [['babel-plugin-react-compiler']],
      },
    }),
  ],
  server: {
    proxy: hybridProxy,
  },
  preview: {
    proxy: hybridProxy,
  },
})
