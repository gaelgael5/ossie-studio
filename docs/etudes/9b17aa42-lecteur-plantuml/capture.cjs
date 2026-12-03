// Vérifie et capture la démonstration de l'étude 9b17aa42.
//
//   node capture.cjs            sert ce dossier sur 127.0.0.1, ouvre les pages dans Chromium
//                               (Playwright), COUPE tout accès réseau hors de 127.0.0.1, écrit
//                               les captures dans captures/ et captures/rapport-reseau.json.
//                               Code de sortie 1 si une page a tenté un appel extérieur.
//   node capture.cjs --servir   sert seulement ce dossier, pour l'ouvrir dans un navigateur.
//
// Prérequis : ./preparer.sh ; Playwright et Chromium installés (require('playwright')).
const http = require('node:http')
const fs = require('node:fs')
const path = require('node:path')

const ICI = __dirname
const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json', '.wasm': 'application/wasm', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.puml': 'text/plain; charset=utf-8', '.txt': 'text/plain; charset=utf-8',
  '.map': 'application/json',
}

function servir() {
  const serveur = http.createServer((req, res) => {
    const chemin = decodeURIComponent(new URL(req.url, 'http://x').pathname)
    const fichier = path.normalize(path.join(ICI, chemin === '/' ? '/index.html' : chemin))
    // Le chemin demandé reste dans ce dossier (les liens symboliques de liens/ et
    // node_modules/ sont suivis ensuite par le système de fichiers).
    if (!fichier.startsWith(ICI + path.sep)) { res.writeHead(403).end(); return }
    fs.readFile(fichier, (err, data) => {
      if (err) { res.writeHead(404).end(); return }
      res.writeHead(200, { 'Content-Type': TYPES[path.extname(fichier)] || 'application/octet-stream' })
      res.end(data)
    })
  })
  return new Promise((ok) => serveur.listen(Number(process.env.PORT || 0), '127.0.0.1', () => ok(serveur)))
}

async function capturer(navigateur, origine, page, sortie, rapportGlobal) {
  const onglet = await navigateur.newPage({ viewport: { width: 1760, height: 1000 } })
  const bloquees = []
  const locales = []
  await onglet.route('**/*', (route) => {
    const u = route.request().url()
    if (u.startsWith(origine + '/') || u.startsWith('data:') || u.startsWith('blob:')) {
      locales.push(u.slice(origine.length))
      return route.continue()
    }
    bloquees.push(u)
    return route.abort('blockedbyclient')
  })
  const consoleMsgs = []
  onglet.on('console', (m) => { if (m.type() === 'error' || m.type() === 'warning') consoleMsgs.push(`[${m.type()}] ${m.text()}`) })
  onglet.on('pageerror', (e) => consoleMsgs.push(`[pageerror] ${e.message}`))
  const t0 = Date.now()
  await onglet.goto(`${origine}/${page}`)
  await onglet.waitForFunction(() => window.__fini === true, null, { timeout: 180000 })
  const duree = Date.now() - t0
  await onglet.waitForTimeout(300)
  await onglet.screenshot({ path: path.join(ICI, 'captures', `${sortie}.png`), fullPage: true })
  const articles = await onglet.$$('article.cas')
  const noms = ['1-sequence', '2-c4', '3-composants']
  for (let i = 0; i < articles.length && page === 'index.html'; i += 1) {
    await articles[i].screenshot({ path: path.join(ICI, 'captures', `${noms[i] ?? 'cas-' + i}.png`) })
  }
  const rapportPage = await onglet.evaluate(() => window.__rapport ?? null)
  rapportGlobal.pages.push({ page, duree_ms: duree, requetes_locales: locales.length,
    requetes_exterieures_bloquees: bloquees, console: consoleMsgs, rapport: rapportPage })
  await onglet.close()
  return bloquees.length
}

async function main() {
  const serveur = await servir()
  const origine = `http://127.0.0.1:${serveur.address().port}`
  if (process.argv.includes('--servir')) {
    console.log(`Démonstration servie sur ${origine}/ (Ctrl+C pour arrêter)`)
    return
  }
  const { chromium } = require('playwright')
  const navigateur = await chromium.launch()
  fs.mkdirSync(path.join(ICI, 'captures'), { recursive: true })
  const rapport = { date: new Date().toISOString(), navigateur: navigateur.version(), pages: [] }
  let exterieures = 0
  exterieures += await capturer(navigateur, origine, 'index.html', 'demo-complete', rapport)
  exterieures += await capturer(navigateur, origine, 'banc-genres.html', 'banc-genres', rapport)
  await navigateur.close()
  serveur.close()
  fs.writeFileSync(path.join(ICI, 'captures', 'rapport-reseau.json'), JSON.stringify(rapport, null, 2) + '\n')
  for (const p of rapport.pages) {
    console.log(`${p.page} : ${p.duree_ms} ms, ${p.requetes_locales} requêtes locales, ${p.requetes_exterieures_bloquees.length} requête(s) extérieure(s)`)
  }
  if (exterieures > 0) { console.error('ÉCHEC : une page a tenté un appel réseau extérieur.'); process.exit(1) }
}

main().catch((e) => { console.error(e); process.exit(1) })
