// @vitest-environment node
import { beforeAll, describe, expect, it } from 'vitest'
import { createEngine, svgTexts } from './engine'
import type { Engine } from './engine'
import type { PlantUmlOutcome } from './types'

// Banc des genres du lecteur PlantUML (ticket docflow 035c5fe0) : le vrai moteur
// @plantuml/core, le même cœur que le Web Worker (`engine.ts`), rejoué sur le corpus de
// l'étude 9b17aa42 (`corpus/`, diagrammes publics sous licence, provenance dans
// `corpus/SOURCES.txt`). Sous Node : le DOM du worker (`domShim.ts`) mesure le texte par
// approximation, le dessin est moins juste qu'au navigateur, le genre se rend de même.
// Le banc prouve aussi qu'aucune requête ne part : `fetch`, `XMLHttpRequest`… sont
// interceptés et comptés pendant tous les rendus.

const files = import.meta.glob<string>('./corpus/*.puml', { query: '?raw', import: 'default', eager: true })
const corpus = (name: string): string => {
  const text = files[`./corpus/${name}.puml`]
  if (text === undefined) throw new Error(`corpus absent : ${name}`)
  return text
}

let engine: Engine

beforeAll(() => {
  // Graphviz cherche `location` quand il n'y a pas de `document` (comme dans un worker).
  Object.assign(globalThis, { location: new URL('http://localhost/') })
  engine = createEngine(
    globalThis as unknown as Record<string, unknown>,
    {
      viz: () => import('@plantuml/core/viz-global.js'),
      engine: () => import('@plantuml/core'),
      library: (name) => (name === 'c4' ? import('./stdlib/c4.min.js') : import('./stdlib/archimate.min.js')),
      support: (name) => (name === 'themes' ? import('@plantuml/core/themes.js') : import('@plantuml/core/openiconic.js')),
    },
    'http://localhost/',
  )
}, 60_000)

function render(text: string, includes: { path: string; text: string }[] = []): Promise<PlantUmlOutcome> {
  return engine.render({ text, origin: 'docs/archi/diagramme.puml', includes })
}

/** Le genre est dessiné : un SVG, pas l'image d'erreur du moteur. */
function drawn(outcome: PlantUmlOutcome): string {
  if ('error' in outcome) throw new Error(`non dessiné : ${JSON.stringify(outcome.error)}`)
  expect(outcome.svg).toMatch(/^<svg/)
  // Les libellés du dessin, espaces insécables comprises.
  return svgTexts(outcome.svg).join(' ').replace(/\s+/g, ' ')
}

const DRAWN = [
  ['composants', 'composants-pitstop-building-blocks', 'Notification'],
  ['C4 conteneurs (include d’URL remplacé)', 'c4-bigbank-container', 'Internet Banking'],
  ['C4 dynamique (include d’URL remplacé)', 'c4-dynamique', 'Message Bus'],
  ['ArchiMate', 'archimate', 'Expose api'],
  ['activité', 'activite-3', 'Generator stage'],
  ['activité (ancienne syntaxe)', 'activite-ancienne', 'Build with Gradle'],
  ['états', 'etats', 'Unconfigured'],
  ['cas d’utilisation', 'cas-utilisation', 'Validate Input PBF'],
  ['déploiement', 'deploiement', 'Cloud Load Balancer'],
  ['objets', 'objets', 'user1'],
  ['classes', 'classes', 'TestRunEngine'],
  ['entité-relation', 'entite-relation', 'Customer'],
  ['Gantt', 'gantt', 'Day 1'],
  ['mindmap', 'mindmap', 'vbmeta'],
  ['WBS', 'wbs', 'Checklist'],
  ['Chen', 'chen', 'Cliente'],
  ['JSON', 'json', 'fruit'],
  ['YAML', 'yaml', 'testSpec'],
  ['timing', 'timing', 'HTTP Server'],
  ['Salt', 'salt', 'filters'],
  ['EBNF', 'ebnf', 'prefix'],
  ['expression régulière', 'regex', 'A-Z'],
] as const

describe('banc des genres PlantUML (ticket 035c5fe0)', () => {
  it.each(DRAWN)('%s : dessiné', async (_label, file, expected) => {
    const svg = drawn(await render(corpus(file)))
    expect(svg).toContain(expected)
  }, 60_000)

  it('C4 avec !include <C4/…> : la bibliothèque embarquée est chargée', async () => {
    const text = `@startuml
!include <C4/C4_Container>
title Boutique en ligne
Person(client, "Client")
System_Boundary(boutique, "Boutique") {
  Container(web, "Site web", "React")
  ContainerDb(base, "Base des commandes", "PostgreSQL")
}
Rel(client, web, "Commande")
Rel(web, base, "Enregistre")
@enduml`
    const outcome = await render(text)
    expect(drawn(outcome)).toContain('Base des commandes')
    expect(outcome.warnings).toEqual([])
  }, 60_000)

  it('include d’URL vers C4 : remplacé par la bibliothèque embarquée, avec un avertissement', async () => {
    const outcome = await render(corpus('c4-dynamique'))
    drawn(outcome)
    expect(outcome.warnings).toEqual([
      { code: 'url_include_replaced', line: 2, params: { include: '<C4/C4_Dynamic>', library: 'C4-PlantUML 2.13.0' } },
    ])
  }, 60_000)

  it('formes SDL dans une branche d’activité : redessinées en actions simples, avec un avertissement', async () => {
    const outcome = await render(corpus('activite'))
    drawn(outcome)
    expect(outcome.warnings.map((w) => w.code)).toEqual(['sdl_shapes_simplified'])
  }, 60_000)

  it.each([
    ['nwdiag', 'reseau-nwdiag', 'unsupported_kind'],
    ['ditaa', 'ditaa', 'unsupported_kind'],
    ['chronologie', 'chronologie', 'kind_not_recognized'],
  ] as const)('%s : non dessiné, avec sa raison', async (_label, file, code) => {
    const outcome = await render(corpus(file))
    expect('error' in outcome && outcome.error.code).toBe(code)
  }, 60_000)

  it('bibliothèque non embarquée : message clair, le moteur n’est pas sollicité', async () => {
    const outcome = await render('@startuml\n!include <awslib/AWSCommon>\nAlice -> Bob\n@enduml')
    expect(outcome).toEqual({
      error: { code: 'library_not_embedded', line: 2, params: { library: 'awslib' } },
      warnings: [],
    })
  })

  it('erreur de syntaxe : le message porte la ligne', async () => {
    const outcome = await render('@startuml\nclass Commande {\n  +int numero\n}\nCommande -->> \n@enduml')
    expect('error' in outcome && outcome.error.code).toBe('syntax')
    expect('error' in outcome && outcome.error.line).toBe(5)
  }, 60_000)

  it('include local : le fichier collecté est fourni au moteur, relatif au diagramme', async () => {
    const text = '@startuml\n!include ../commun/macros.iuml\nBOUTIQUE(panier, "Panier du client")\n@enduml'
    const macros = '!procedure BOUTIQUE($id, $libelle)\nrectangle "$libelle" as $id\n!endprocedure\n'
    const outcome = await render(text, [{ path: 'docs/commun/macros.iuml', text: macros }])
    expect(drawn(outcome)).toContain('Panier du client')
    const missing = await render(text)
    expect('error' in missing && missing.error.code).toBe('include_failed')
  }, 60_000)

  it('aucune requête vers l’extérieur pendant tous ces rendus', async () => {
    expect(engine.networkAttempts()).toEqual([])
    // L'interception était bien en place : un essai est refusé et compté.
    await expect(fetch('https://example.org/sonde')).rejects.toThrow(/refused/)
    expect(() => new XMLHttpRequest().open('GET', 'https://example.org/sonde2')).toThrow(/refused/)
    expect(engine.networkAttempts()).toEqual(['https://example.org/sonde', 'https://example.org/sonde2'])
  })
})
