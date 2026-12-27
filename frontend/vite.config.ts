import { cpSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Keep the WASM loader and binaries on the same origin, including offline builds.
const visionDir = dirname(createRequire(import.meta.url).resolve('@mediapipe/tasks-vision'))
cpSync(join(visionDir, 'wasm'), join(import.meta.dirname, 'public/vision-wasm'), {recursive:true})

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
