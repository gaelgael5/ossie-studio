import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath } from 'node:url'

export default defineConfig({
  plugins: [react()],
  // Repère de construction (bug 926b3dc1) : ajouté à l'adresse des composants d'édition
  // servis par le backend, il change à chaque déploiement (voir src/assetBuild.ts).
  define: { __BUILD_ID__: JSON.stringify(Date.now().toString(36)) },
  // Travailleurs en modules ES (comme Miles) : celui de monaco-yaml se découpe en
  // morceaux, qu'un travailleur « iife » ne sait pas charger — Monaco retombait alors
  // sur le fil principal, sans service YAML (éditeur de modèle des référentiels).
  worker: { format: 'es' },
  server: {
    // En dev, l'API du backend est servie à part : on relaie /api vers elle.
    proxy: {
      '/api': 'http://localhost:8000',
      '/mcp': 'http://localhost:8000',
      '/public/': 'http://localhost:8000',
      '/.well-known/oauth-': 'http://localhost:8000',
      '^/(authorize|token|register|revoke)$': 'http://localhost:8000',
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './src/test-setup.ts',
    // Vitest vide les CSS importés. Exception : l'import en texte (`?raw`),
    // dont styles.test.ts a besoin pour lire les tokens.
    css: { include: /\.css\?raw$/ },
    // swagger-ui-react choisit sa copie de Swagger UI par condition d'import : sous Node (Vitest),
    // celle qui embarque son propre React 18, que React 19 refuse d'afficher. Les tests
    // prennent la copie du navigateur, celle que la construction livre.
    alias: [
      {
        find: /^#swagger-ui$/,
        replacement: fileURLToPath(new URL('./node_modules/swagger-ui-react/swagger-ui-es-bundle-core.js', import.meta.url)),
      },
    ],
    server: { deps: { inline: ['swagger-ui-react'] } },
  },
})
