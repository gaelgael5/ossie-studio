import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { BUILD_ID, withBuild } from './assetBuild'
import { loadUrbanArchimate } from './cartographie/urbanArchimate'
import { loadUrbanBpmn } from './cartographie/urbanBpmn'
import { loadUrbanDmn } from './cartographie/urbanDmn'
import { loadUrbanSequence } from './cartographie/urbanSequence'
import JsltEditor from './imports/JsltEditor'
import { loadUrbanClass } from './urbanClass'

// Les composants d'édition servis par le backend (bugs 926b3dc1, 6b5aa6d4) : chaque fichier
// que la page leur demande porte le repère de construction du frontend. Le backend les
// sert en `no-cache` (test_editor_assets.py), ce qui couvre aussi une montée de paquet
// sans nouvelle construction du frontend.

const head = (selector: string) => document.head.querySelector(selector)?.getAttribute(selector.startsWith('link') ? 'href' : 'src')

describe('Composants d’édition : le repère de construction dans l’adresse', () => {
  it('ajouté en paramètre, après ceux déjà présents', () => {
    expect(BUILD_ID).toBeTruthy()
    expect(withBuild('/api/archimate/urban-archimate.js')).toBe(`/api/archimate/urban-archimate.js?v=${encodeURIComponent(BUILD_ID)}`)
    expect(withBuild('/a.js?x=1')).toBe(`/a.js?x=1&v=${encodeURIComponent(BUILD_ID)}`)
  })

  it('urban-archimate, urban-bpmn, urban-dmn : le module', () => {
    // jsdom ne charge pas les scripts : les promesses restent en attente, sans effet.
    void loadUrbanArchimate()
    void loadUrbanBpmn()
    void loadUrbanDmn()
    expect(head('script[src^="/api/archimate/"]')).toBe(withBuild('/api/archimate/urban-archimate.js'))
    expect(head('script[src^="/api/bpmn/"]')).toBe(withBuild('/api/bpmn/urban-bpmn.js'))
    expect(head('script[src^="/api/dmn/"]')).toBe(withBuild('/api/dmn/urban-dmn.js'))
  })

  it('urban-sequence : la feuille de style (le module est importé à la même adresse)', async () => {
    // Le module n'existe pas sous Vitest : l'import échoue, la feuille est déjà posée.
    await expect(loadUrbanSequence()).rejects.toThrow('urban-sequence introuvable')
    expect(head('link[data-urban-sequence]')).toBe(withBuild('/api/sequence/urban-sequence.css'))
  })

  it('urban-class : la feuille de style (le module est importé à la même adresse)', async () => {
    await expect(loadUrbanClass()).rejects.toThrow('urban-class introuvable')
    expect(head('link[data-urban-class]')).toBe(withBuild('/api/class/urban-class.css'))
  })

  it('éditeur JSLT (urban-json-editor) : le module et la feuille de style', () => {
    render(<JsltEditor value="" onChange={() => undefined} readOnly={false} ariaLabel="Template" />)
    expect(head('script[src^="/api/jslt-editor/"]')).toBe(withBuild('/api/jslt-editor/jslt-editor.js'))
    expect(head('link[href^="/api/jslt-editor/"]')).toBe(withBuild('/api/jslt-editor/jslt-editor.css'))
  })
})
