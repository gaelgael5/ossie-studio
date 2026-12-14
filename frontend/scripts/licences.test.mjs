// @vitest-environment node
import { mkdtempSync, mkdirSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { collect, detectFromText, embedded } from './licences.mjs'

// Ticket d66ecb98 : la liste des paquets npm distribués, générée depuis package-lock.json.

function pkg(root, path, manifest, licence) {
  const dir = join(root, path)
  mkdirSync(dir, { recursive: true })
  writeFileSync(join(dir, 'package.json'), JSON.stringify(manifest))
  if (licence) writeFileSync(join(dir, 'LICENSE'), licence)
}

describe('licences.mjs (ticket d66ecb98)', () => {
  it('garde les paquets distribués, écarte les devDependencies et les optionnels non installés', () => {
    const root = mkdtempSync(join(tmpdir(), 'licences-'))
    writeFileSync(join(root, 'package-lock.json'), JSON.stringify({
      lockfileVersion: 3,
      packages: {
        '': { name: 'app' },
        'node_modules/react': { version: '18.3.1', license: 'MIT' },
        'node_modules/vitest': { version: '2.0.0', license: 'MIT', dev: true },
        'node_modules/typescript': { version: '5.0.0', devOptional: true },
        'node_modules/@esbuild/darwin-arm64': { version: '0.1.0', optional: true },
        'node_modules/sans-licence': { version: '1.0.0' },
        'node_modules/texte-seul': { version: '1.0.0' },
      },
    }))
    pkg(root, 'node_modules/react', { name: 'react', version: '18.3.1', license: 'MIT', homepage: 'https://react.dev' }, 'MIT License\nCopyright Meta')
    pkg(root, 'node_modules/vitest', { name: 'vitest', version: '2.0.0' })
    pkg(root, 'node_modules/typescript', { name: 'typescript', version: '5.0.0' })
    pkg(root, 'node_modules/sans-licence', { name: 'sans-licence', version: '1.0.0' })
    pkg(root, 'node_modules/texte-seul', { name: 'texte-seul', version: '1.0.0', repository: { url: 'git+https://x.org/t.git' } },
      'Permission is hereby granted, free of charge, to any person')
    const list = collect(root)
    expect(list.map((c) => [c.name, c.license])).toEqual([
      ['react', 'MIT'],
      ['sans-licence', ''],
      ['texte-seul', 'MIT'],
    ])
    expect(list[0]).toMatchObject({ version: '18.3.1', url: 'https://react.dev', text: 'MIT License\nCopyright Meta' })
    expect(list[2]?.url).toBe('https://x.org/t')
  })

  it('reconnaît une licence à son texte', () => {
    expect(detectFromText('GNU GENERAL PUBLIC LICENSE Version 3')).toBe('GPL')
    expect(detectFromText('SIL OPEN FONT LICENSE Version 1.1')).toBe('OFL-1.1')
    expect(detectFromText('rien de connu')).toBe('')
  })

  it('ajoute les composants embarqués hors du lockfile, avec le texte de leur fichier (ticket 035c5fe0)', () => {
    const root = mkdtempSync(join(tmpdir(), 'licences-'))
    mkdirSync(join(root, 'scripts'))
    mkdirSync(join(root, 'stdlib'))
    writeFileSync(join(root, 'stdlib', 'LICENCES.txt'), 'provenance et empreinte\n')
    writeFileSync(join(root, 'scripts', 'licences-embarquees.json'), JSON.stringify([
      { name: 'Graphviz', version: '14.1.1', license: 'EPL-1.0', url: 'https://graphviz.org', text: 'compilé' },
      { name: 'Bibliothèque', version: '1.0', license: 'MIT', url: 'https://example.org', textFile: 'stdlib/LICENCES.txt' },
    ]))
    expect(embedded(root)).toEqual([
      { name: 'Graphviz', version: '14.1.1', license: 'EPL-1.0', url: 'https://graphviz.org', text: 'compilé' },
      { name: 'Bibliothèque', version: '1.0', license: 'MIT', url: 'https://example.org', text: 'provenance et empreinte' },
    ])
    expect(embedded(mkdtempSync(join(tmpdir(), 'licences-')))).toEqual([])
  })

  it('la liste du dépôt nomme le moteur PlantUML et ses bibliothèques, licence vérifiée', () => {
    const names = embedded(join(import.meta.dirname, '..')).map((c) => [c.name, c.license])
    expect(names).toEqual([
      ['Graphviz', 'EPL-1.0'],
      ['Viz.js', 'MIT'],
      ['C4-PlantUML', 'MIT'],
      ['Archimate-PlantUML', 'MIT'],
    ])
  })
})
