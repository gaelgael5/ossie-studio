import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiRequestError } from '../errors'
import { exportFailure, exportSession, hostFilename, readCapabilities, supportsExport, toDiagramExport } from './urbanExport'
import type { ExportCapabilities, ExportRequest, ExportResult } from './urbanExport'

// Le standard d'export des composants urban-* vu d'Ossie (ticket 13c856d1) : découverte,
// erreurs, et session d'export sur un élément jamais mis dans la page.

const CAPS: ExportCapabilities = {
  standard: '1',
  component: { name: 'urban-essai', version: '9.9.9' },
  formats: [
    {
      id: 'svg',
      label: 'SVG',
      mediaType: 'image/svg+xml',
      extension: 'svg',
      output: 'text',
      scope: 'document',
      genres: [{ id: 'diagram', label: 'Diagramme' }],
      versions: [{ id: '1.1', label: 'SVG 1.1' }],
      options: [],
    },
  ],
}

function result(request: ExportRequest, extra: Partial<ExportResult> = {}): ExportResult {
  return {
    format: request.format,
    genre: request.genre ?? 'diagram',
    version: request.version ?? '1.1',
    mediaType: 'image/svg+xml',
    filename: 'essai.svg',
    content: '<svg/>',
    counts: { exported: { element: 2 }, skipped: { note: 1 } },
    warnings: [{ code: 'EXPORT_NOTE_SKIPPED', message: 'note laissée de côté', itemId: 'N1' }],
    ...extra,
  }
}

/** Un élément de remplacement qui suit le standard et retient ce qu'on lui demande. */
class Essai extends HTMLElement {
  static caps: unknown = CAPS
  static refuse: unknown = null
  filled = 0
  requests: ExportRequest[] = []
  /** L'élément était-il dans la page à chaque export ? */
  inPage: boolean[] = []
  getExportCapabilities() {
    return Promise.resolve(Essai.caps as ExportCapabilities)
  }
  async exportDiagram(request: ExportRequest) {
    this.requests.push(request)
    this.inPage.push(this.isConnected)
    await Promise.resolve()
    if (Essai.refuse) throw Essai.refuse
    return result(request)
  }
}
customElements.define('urban-essai', Essai)

afterEach(() => {
  Essai.caps = CAPS
  Essai.refuse = null
  document.body.replaceChildren()
})

function session(fill: (element: Essai) => Promise<void> = async (element) => void (element.filled += 1)) {
  let made: Essai | null = null
  const define = vi.fn(() => Promise.resolve())
  const built = exportSession({
    tag: 'urban-essai',
    define,
    fill: (element) => {
      made = element as Essai
      return fill(made)
    },
  })
  return { built, define, element: () => made as Essai | null }
}

describe('découverte', () => {
  it('un élément sans les deux méthodes ne suit pas le standard', async () => {
    expect(supportsExport(document.createElement('div'))).toBe(false)
    expect(await readCapabilities(document.createElement('div'))).toBeNull()
    expect(supportsExport(document.createElement('urban-essai'))).toBe(true)
  })

  it('les capacités d’un composant au standard, sans l’avoir mis dans la page', async () => {
    const element = document.createElement('urban-essai')
    expect(await readCapabilities(element)).toEqual(CAPS)
    expect(element.isConnected).toBe(false)
  })

  it('une autre version du standard, une réponse illisible ou un rejet : ignorés sans erreur', async () => {
    const element = document.createElement('urban-essai')
    Essai.caps = { ...CAPS, standard: '2' }
    expect(await readCapabilities(element)).toBeNull()
    Essai.caps = { standard: '1' }
    expect(await readCapabilities(element)).toBeNull()
    Essai.caps = null
    expect(await readCapabilities(element)).toBeNull()
    const broken = { getExportCapabilities: () => Promise.reject(new Error('cassé')), exportDiagram: () => Promise.reject(new Error('x')) }
    expect(await readCapabilities(broken)).toBeNull()
  })

  it('un format mal décrit est écarté, les autres restent', async () => {
    Essai.caps = { ...CAPS, formats: [...CAPS.formats, { id: 'png', genres: [], versions: [{ id: '1.2', label: 'PNG' }] }, { id: 'txt' }] }
    const read = await readCapabilities(document.createElement('urban-essai'))
    expect(read?.formats.map((f) => f.id)).toEqual(['svg'])
  })

  it('un composant qui ne se charge pas n’annonce rien', async () => {
    const built = exportSession({ tag: 'urban-essai', define: () => Promise.reject(new Error('introuvable')), fill: () => Promise.resolve() })
    expect(await built.capabilities()).toBeNull()
  })
})

describe('erreurs du composant', () => {
  it('un code du standard devient une erreur traduisible, avec ce qui était demandé', () => {
    const failure = exportFailure({ name: 'ExportError', code: 'EXPORT_VIEW_UNKNOWN', message: 'vue inconnue', detail: { requested: 'V9', accepted: ['V1'] } })
    expect(failure).toBeInstanceOf(ApiRequestError)
    expect(failure.body).toEqual({ error: 'export_view_unknown', error_args: { detail: 'V9' } })
    expect(exportFailure({ code: 'EXPORT_NO_DOCUMENT', message: 'aucun document' }).body.error).toBe('export_no_document')
  })

  it('un échec interne ou une erreur hors standard : `export_failed`, avec son message', () => {
    expect(exportFailure({ code: 'EXPORT_FAILED', message: 'image trop grande' }).body).toEqual({
      error: 'export_failed',
      error_args: { detail: 'image trop grande' },
    })
    expect(exportFailure(new Error('boum')).body).toEqual({ error: 'export_failed', error_args: { detail: 'boum' } })
    expect(exportFailure({ code: 'AUTRE_CHOSE', message: 'x' }).body.error).toBe('export_failed')
  })

  it('une erreur de l’API garde son code', () => {
    const api = new ApiRequestError({ error: 'sequence_not_found' }, 404)
    expect(exportFailure(api)).toBe(api)
  })
})

describe('résultat du composant', () => {
  it('texte : nom de fichier, vues, compteurs et avertissements du composant', () => {
    const shown = toDiagramExport(
      result({ format: 'svg' }, { view: { id: 'V2', label: 'Détail' }, views: [{ id: 'V1', label: 'Ensemble' }, { id: 'V2', label: 'Détail' }] }),
    )
    expect(shown).toEqual({
      text: '<svg/>',
      filename: 'essai.svg',
      view: 'V2',
      views: [{ id: 'V1', name: 'Ensemble' }, { id: 'V2', name: 'Détail' }],
      nodes: 0,
      connections: 0,
      skipped: { note: 1 },
      component: {
        mediaType: 'image/svg+xml',
        bytes: undefined,
        exported: { element: 2 },
        warnings: [{ code: 'EXPORT_NOTE_SKIPPED', message: 'note laissée de côté' }],
      },
    })
  })

  it('binaire : les octets tels que le composant les rend, aucun texte', () => {
    const bytes = new Uint8Array([0x89, 0x50, 0x4e, 0x47])
    const shown = toDiagramExport(result({ format: 'png' }, { content: bytes, mediaType: 'image/png', filename: 'essai.png' }))
    expect(shown.text).toBe('')
    expect(shown.component?.bytes).toBe(bytes)
    expect(shown.filename).toBe('essai.png')
  })
})

describe('nom du fichier (Gael, 05/12/2026 : Ossie impose son nom)', () => {
  it('la base est celle d’Ossie, l’extension celle du fichier du composant', () => {
    // urban-sequence nomme `sequence.png` toute séquence sans titre.
    expect(hostFilename('seq-paiement', 'sequence.png', 'png')).toBe('seq-paiement.png')
    // L'extension n'est pas toujours l'identifiant du format.
    expect(hostFilename('seq-paiement', 'paiement.mmd', 'mermaid')).toBe('seq-paiement.mmd')
    expect(hostFilename('boutique-applicatif', 'Boutique.v2.archimate.xml', 'archimate-exchange')).toBe('boutique-applicatif.xml')
  })

  it('un nom proposé sans extension : celle du format demandé', () => {
    expect(hostFilename('prc-commande', 'Prise de commande', 'bpmn')).toBe('prc-commande.bpmn')
    expect(hostFilename('prc-commande', '', 'bpmn')).toBe('prc-commande.bpmn')
    expect(hostFilename('prc-commande', undefined, 'bpmn')).toBe('prc-commande.bpmn')
    expect(hostFilename('prc-commande', 'commande.', 'svg')).toBe('prc-commande.svg')
    // Un point dans le titre n'est pas une extension : rien de ce titre ne passe dans le nom.
    expect(hostFilename('prc-commande', 'Commande v1.2 finale', 'svg')).toBe('prc-commande.svg')
    expect(hostFilename('prc-commande', 'a.b/c', 'svg')).toBe('prc-commande.svg')
  })
})

describe('session d’export', () => {
  it('l’élément est chargé une fois, jamais mis dans la page, et sert tous les exports', async () => {
    const { built, define, element } = session()
    const first = await built.produce({ format: 'svg' })
    await built.produce({ format: 'svg', options: { margin: 10 } })
    expect(first.filename).toBe('essai.svg')
    expect(define).toHaveBeenCalledTimes(1)
    expect(element()?.filled).toBe(1)
    expect(element()?.requests).toEqual([{ format: 'svg' }, { format: 'svg', options: { margin: 10 } }])
    expect(element()?.inPage).toEqual([false, false])
    expect(document.body.children).toHaveLength(0)
  })

  it('thème de l’hôte : l’élément est posé masqué dans la page le temps de l’export, puis retiré', async () => {
    const { built, element } = session()
    await built.produce({ format: 'svg', options: { theme: 'current' } })
    expect(element()?.inPage).toEqual([true])
    expect(element()?.style.display).toBe('none')
    expect(element()?.isConnected).toBe(false)
    await built.produce({ format: 'svg', options: { theme: 'light' } })
    expect(element()?.inPage).toEqual([true, false])
  })

  it('deux exports lancés ensemble se suivent : aucun ne retire la page à l’autre', async () => {
    const { built, element } = session()
    await Promise.all([
      built.produce({ format: 'svg', options: { theme: 'current' } }),
      built.produce({ format: 'svg', options: { theme: 'current' } }),
    ])
    expect(element()?.inPage).toEqual([true, true])
    expect(element()?.isConnected).toBe(false)
  })

  it('l’erreur du composant est rendue avec son code ; l’export suivant se fait', async () => {
    const { built, element } = session()
    Essai.refuse = { name: 'ExportError', code: 'EXPORT_OPTION_INVALID', message: 'hors bornes', detail: { requested: 'scale' } }
    await expect(built.produce({ format: 'svg', options: { theme: 'current' } })).rejects.toMatchObject({
      body: { error: 'export_option_invalid', error_args: { detail: 'scale' } },
    })
    // Retiré de la page même après un refus.
    expect(element()?.isConnected).toBe(false)
    Essai.refuse = null
    await expect(built.produce({ format: 'svg' })).resolves.toMatchObject({ filename: 'essai.svg' })
  })

  it('un chargement manqué est rendu comme une erreur, et retenté à la demande suivante', async () => {
    let attempts = 0
    const { built } = session(async () => {
      attempts += 1
      if (attempts === 1) throw new ApiRequestError({ error: 'sequence_not_found' }, 404)
    })
    await expect(built.produce({ format: 'svg' })).rejects.toMatchObject({ body: { error: 'sequence_not_found' } })
    await expect(built.produce({ format: 'svg' })).resolves.toMatchObject({ filename: 'essai.svg' })
    expect(attempts).toBe(2)
  })

  it('un composant sans `exportDiagram` : erreur dite, pas d’export', async () => {
    const built = exportSession({ tag: 'div', define: () => Promise.resolve(), fill: () => Promise.resolve() })
    await expect(built.produce({ format: 'svg' })).rejects.toMatchObject({ body: { error: 'export_failed' } })
  })
})
