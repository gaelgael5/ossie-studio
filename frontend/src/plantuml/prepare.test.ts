import { describe, expect, it } from 'vitest'
import { prepare } from './prepare'
import { resolveInclude } from './includePath'

// Ticket docflow 035c5fe0 : aucune requête vers l'extérieur, bibliothèques embarquées
// (C4, ArchiMate) seulement, et la même résolution des `!include` que la collecte.

describe('prepare : un texte rendu sans réseau', () => {
  it('include d’URL vers C4 ou ArchiMate : remplacé par la bibliothèque embarquée', () => {
    const out = prepare(
      [
        '@startuml',
        '!include https://raw.githubusercontent.com/plantuml-stdlib/C4-PlantUML/master/C4_Container.puml',
        '  !include https://raw.githubusercontent.com/plantuml-stdlib/Archimate-PlantUML/master/Archimate.puml',
        '@enduml',
      ].join('\n'),
    )
    expect(out.text.split('\n')).toEqual(['@startuml', '!include <C4/C4_Container>', '  !include <archimate/Archimate>', '@enduml'])
    expect(out.warnings.map((w) => [w.code, w.line, w.params.include])).toEqual([
      ['url_include_replaced', 2, '<C4/C4_Container>'],
      ['url_include_replaced', 3, '<archimate/Archimate>'],
    ])
    expect(out.blocked).toBeNull()
  })

  it('autre include d’URL et thème distant : neutralisés, la ligne garde sa place', () => {
    const out = prepare(
      [
        '@startuml',
        '!define GABARITS https://example.org/gabarits',
        '!include GABARITS/commun.puml',
        '!theme sobre from https://example.org/themes',
        'Alice -> Bob',
        '@enduml',
      ].join('\n'),
    )
    const lines = out.text.split('\n')
    expect(lines).toHaveLength(6)
    expect(lines[2]).toMatch(/^' /)
    expect(lines[3]).toMatch(/^' /)
    expect(out.warnings).toEqual([
      { code: 'url_include_dropped', line: 3, params: { url: 'https://example.org/gabarits/commun.puml' } },
      { code: 'remote_theme_dropped', line: 4, params: {} },
    ])
  })

  it('bibliothèque non embarquée : le rendu est empêché, avec le nom et la ligne', () => {
    const out = prepare('@startuml\n!include <C4/C4_Context>\n!include <awslib/AWSCommon>\n@enduml')
    expect(out.blocked).toEqual({ code: 'library_not_embedded', line: 3, params: { library: 'awslib' } })
    expect(prepare('@startuml\n!include <azure/AzureCommon>\n@enduml').blocked?.params.library).toBe('azure')
    expect(prepare('@startuml\n!include <archimate/Archimate>\n@enduml').blocked).toBeNull()
  })

  it('include local : laissé au moteur, qui le demande à la page', () => {
    const out = prepare('@startuml\n!include ../commun/macros.iuml\n@enduml')
    expect(out.text).toContain('!include ../commun/macros.iuml')
    expect(out.warnings).toEqual([])
    expect(out.blocked).toBeNull()
  })
})

describe('resolveInclude : même règle que la collecte (ticket eb301079)', () => {
  it('relatif au fichier qui inclut', () => {
    expect(resolveInclude('docs/archi/flux.puml', 'macros.iuml')).toBe('docs/archi/macros.iuml')
    expect(resolveInclude('docs/archi/flux.puml', '../commun/s.puml')).toBe('docs/commun/s.puml')
    expect(resolveInclude('flux.puml', './commun/s.puml')).toBe('commun/s.puml')
    expect(resolveInclude('docs/flux.puml', 'commun\\s.puml')).toBe('docs/commun/s.puml')
  })

  it('hors de la source : refusé', () => {
    expect(resolveInclude('docs/flux.puml', '../../secret.iuml')).toBeNull()
    expect(resolveInclude('docs/flux.puml', '../docs/../../secret.iuml')).toBeNull()
    expect(resolveInclude('docs/flux.puml', '/etc/passwd')).toBeNull()
    expect(resolveInclude('docs/flux.puml', 'C:\\secret.iuml')).toBeNull()
  })
})
