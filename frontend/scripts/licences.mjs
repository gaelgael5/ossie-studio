// Page « Licences » (ticket d66ecb98) : la licence de chaque paquet npm distribué dans
// l'interface. Généré au build de l'image (Dockerfile, avant `npm run build`) depuis
// package-lock.json et node_modules, jamais tenu à la main : une dépendance ajoutée
// apparaît sans autre geste. Les devDependencies (outils de build et de test) ne sont pas
// distribuées : les entrées « dev » / « devOptional » du lockfile sont écartées, ainsi que
// les paquets optionnels non installés (binaires d'une autre plateforme).
// Aucune dépendance ajoutée : lecture des fichiers seulement.
//
// Usage : node scripts/licences.mjs public/licences-interface.json
import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const MAX_TEXT = 200_000
const LICENSE_FILE = /^(licen[cs]e|copying|notice)/i

/** La licence reconnue à son texte (marqueurs des licences courantes), sinon "". Même
 *  règle que côté serveur (backend/src/ossie_studio/licences.py). */
export function detectFromText(text) {
  const t = text.split(/\s+/).join(' ').toLowerCase()
  const rules = [
    ['gnu affero general public license', 'AGPL-3.0'],
    ['gnu lesser general public license', 'LGPL'],
    ['gnu general public license', 'GPL'],
    ['mozilla public license', 'MPL-2.0'],
    ['apache license', 'Apache-2.0'],
    ['sil open font license', 'OFL-1.1'],
    ['permission is hereby granted, free of charge', 'MIT'],
    ['permission to use, copy, modify, and/or distribute', 'ISC'],
    ['this is free and unencumbered software', 'Unlicense'],
  ]
  for (const [marker, spdx] of rules) if (t.includes(marker)) return spdx
  if (t.includes('redistribution and use in source and binary forms')) {
    return t.includes('neither the name') ? 'BSD-3-Clause' : 'BSD-2-Clause'
  }
  return ''
}

function licenseOf(manifest, entry) {
  const raw = entry.license ?? manifest.license ?? manifest.licenses
  if (typeof raw === 'string') return raw
  if (raw && typeof raw === 'object' && !Array.isArray(raw) && typeof raw.type === 'string') return raw.type
  if (Array.isArray(raw)) return raw.map((l) => (typeof l === 'string' ? l : l?.type)).filter(Boolean).join(' OR ')
  return ''
}

function urlOf(manifest) {
  if (typeof manifest.homepage === 'string') return manifest.homepage
  const repo = manifest.repository
  const url = typeof repo === 'string' ? repo : repo?.url
  return typeof url === 'string' ? url.replace(/^git\+/, '').replace(/\.git$/, '') : ''
}

function textOf(dir) {
  const files = readdirSync(dir).filter((f) => LICENSE_FILE.test(f)).sort()
  return files
    .map((f) => {
      try {
        return readFileSync(join(dir, f), 'utf8').trim()
      } catch {
        return ''
      }
    })
    .filter(Boolean)
    .join('\n\n')
    .slice(0, MAX_TEXT)
}

export function collect(root) {
  const lock = JSON.parse(readFileSync(join(root, 'package-lock.json'), 'utf8'))
  const seen = new Map()
  for (const [path, entry] of Object.entries(lock.packages ?? {})) {
    if (!path || entry.dev || entry.devOptional || entry.link) continue
    const dir = join(root, path)
    const manifestPath = join(dir, 'package.json')
    if (!existsSync(manifestPath)) continue
    const manifest = JSON.parse(readFileSync(manifestPath, 'utf8'))
    const name = manifest.name ?? path.split('node_modules/').pop()
    const version = manifest.version ?? entry.version ?? ''
    const id = `${name}@${version}`
    if (seen.has(id)) continue
    const text = textOf(dir)
    seen.set(id, { name, version, license: licenseOf(manifest, entry) || detectFromText(text), url: urlOf(manifest), text })
  }
  return [...seen.values()].sort((a, b) => a.name.localeCompare(b.name) || a.version.localeCompare(b.version))
}

/** Les composants distribués hors du lockfile (`scripts/licences-embarquees.json`) :
 *  Graphviz et Viz.js, compilés dans un fichier de @plantuml/core, et les bibliothèques
 *  PlantUML copiées dans src/plantuml/stdlib/ (ticket 035c5fe0). Le lockfile ne les voit
 *  pas : sans cette liste, la page « Licences » les tairait. `textFile` : un fichier du
 *  dépôt dont le texte accompagne la licence (provenance, empreinte). */
export function embedded(root) {
  const path = join(root, 'scripts', 'licences-embarquees.json')
  if (!existsSync(path)) return []
  return JSON.parse(readFileSync(path, 'utf8')).map((c) => ({
    name: c.name,
    version: c.version ?? '',
    license: c.license ?? '',
    url: c.url ?? '',
    text: (c.textFile ? readFileSync(join(root, c.textFile), 'utf8').trim() : c.text ?? '').slice(0, MAX_TEXT),
  }))
}

function main(argv) {
  const target = argv[2]
  if (!target) {
    process.stderr.write('usage : node scripts/licences.mjs <fichier.json>\n')
    return 2
  }
  const components = [...collect(process.cwd()), ...embedded(process.cwd())].sort(
    (a, b) => a.name.localeCompare(b.name) || a.version.localeCompare(b.version),
  )
  for (const c of components) {
    // Journal du build : à vérifier par un humain, sans faire échouer le build.
    if (!c.license) process.stderr.write(`licence à vérifier : ${c.name} ${c.version}\n`)
  }
  writeFileSync(target, JSON.stringify({ generated_at: new Date().toISOString(), components }))
  process.stderr.write(`${components.length} paquets npm listés dans ${target}\n`)
  return 0
}

if (import.meta.url === `file://${process.argv[1]}`) process.exitCode = main(process.argv)
