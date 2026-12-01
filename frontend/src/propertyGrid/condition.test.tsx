import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ModelInspector } from '../referentiels/ModelInspector'
import type { RefModel } from '../referentiels/modelRules'
import { ConditionField, type ConditionTargets, citedFields, staleCitations } from './ConditionField'
import type { PropertySettings } from './valueKinds'

// Ticket 10b654fa : condition d'affichage d'une propriété, expression JSLT sur l'objet
// entier, réglée dans l'Inspecteur commun et testable sur un objet.

// L'éditeur JSLT (Web Component) : un simple champ de saisie.
vi.mock('../imports/JsltEditor', () => ({
  default: ({ value, onChange, ariaLabel, readOnly }: { value: string; onChange: (v: string) => void; ariaLabel: string; readOnly: boolean }) => (
    <textarea aria-label={ariaLabel} value={value} readOnly={readOnly} onChange={(e) => onChange(e.target.value)} />
  ),
}))

const OBSOLETE = '$.statut == "obsolete"'
const MODEL: RefModel = {
  title: 'Applications',
  type: 'object',
  'x-key': ['code'],
  required: ['code'],
  properties: { code: { type: 'string' }, statut: { type: 'string' }, date_decommissionnement: { type: 'string', format: 'date' } },
}
const VALUES = [
  { code: 'A1', statut: 'obsolete' },
  { code: 'A2', statut: 'actif' },
]
const TARGETS: ConditionTargets = {
  options: VALUES.map((v, i) => ({ id: String(i), label: v.code })),
  recordOf: (id) => Promise.resolve(VALUES[Number(id)]),
}

afterEach(() => {
  vi.unstubAllGlobals()
})

/** Le serveur de « Tester sur » : `$.statut == "obsolete"` évalué pour de bon. */
function stubTest() {
  const fetch = vi.fn((_url: string, init?: RequestInit) => {
    const { expression, objet } = JSON.parse(String(init?.body)) as { expression: string; objet: Record<string, unknown> }
    const answer = expression === OBSOLETE ? { affichee: objet.statut === 'obsolete', erreur: null } : { affichee: null, erreur: 'ligne 1, colonne 11 : mismatched input' }
    return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(answer)) })
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

function Harness({ name, model = MODEL, initial = {}, onSettings }: { name: string; model?: RefModel; initial?: Record<string, PropertySettings>; onSettings?: (s: Record<string, PropertySettings>) => void }) {
  const [settings, setSettings] = useState(initial)
  return (
    <ModelInspector
      model={model}
      saved={MODEL}
      name={name}
      readOnly={false}
      onApply={() => undefined}
      onInvalid={() => undefined}
      settings={settings}
      savedSettings={initial}
      onSettings={(next) => {
        setSettings(next)
        onSettings?.(next)
      }}
      conditionTargets={TARGETS}
    />
  )
}

describe('Condition d’affichage (ticket 10b654fa)', () => {
  it('critères 1 et 6 : sur un modèle de référentiel, la condition va dans `proprietes.<p>.condition` ; vide, elle part', async () => {
    const onSettings = vi.fn()
    render(<Harness name="date_decommissionnement" onSettings={onSettings} />)
    const user = userEvent.setup()
    const editor = await screen.findByRole('textbox', { name: 'Condition d’affichage' })
    await user.type(editor, OBSOLETE.replace(/[{[]/g, '$&$&'))
    expect(onSettings).toHaveBeenLastCalledWith({ date_decommissionnement: { condition: OBSOLETE } })
    expect(screen.getByTestId('pg-row-condition')).toHaveClass('modified')
    await user.clear(editor)
    expect(onSettings).toHaveBeenLastCalledWith({})
  })

  it('critères 2 et 3 : « Tester sur » un objet `obsolete` : Affichée ; `actif` : Cachée ; mal formée : le message du moteur', async () => {
    const fetch = stubTest()
    render(<Harness name="date_decommissionnement" initial={{ date_decommissionnement: { condition: OBSOLETE } }} />)
    const user = userEvent.setup()
    const status = screen.getByRole('status')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Tester sur' }), 'A1')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await within(status).findByText('Affichée')).toBeInTheDocument()
    expect(JSON.parse(String(fetch.mock.lastCall?.[1]?.body))).toEqual({ expression: OBSOLETE, objet: VALUES[0] })
    await user.selectOptions(screen.getByRole('combobox', { name: 'Tester sur' }), 'A2')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await within(status).findByText('Cachée')).toBeInTheDocument()
    await user.type(screen.getByRole('textbox', { name: 'Condition d’affichage' }), ' ==')
    await user.click(screen.getByRole('button', { name: 'Tester' }))
    expect(await within(status).findByText(/mismatched input/)).toBeInTheDocument()
  })

  it('critère 4 : une propriété obligatoire n’a pas de condition', async () => {
    render(<Harness name="code" />)
    expect(await screen.findByRole('textbox', { name: 'Condition d’affichage' })).toHaveAttribute('readonly')
    expect(screen.getByText('Une propriété obligatoire est toujours affichée : pas de condition.')).toBeInTheDocument()
  })

  it('critère 4 : obligatoire avec une condition déjà là : signalée', () => {
    render(<ConditionField value={OBSOLETE} saved={OBSOLETE} required readOnly={false} onChange={() => undefined} />)
    expect(screen.getByText(/retirez la condition, ou rendez la propriété facultative/)).toBeInTheDocument()
  })

  it('masquée dans les fiches : avertissement, le masquage l’emporte', () => {
    render(<ConditionField value={OBSOLETE} saved="" required={false} hiddenInSheets readOnly={false} onChange={() => undefined} />)
    expect(screen.getByText('La propriété est masquée dans les fiches : le masquage l’emporte sur la condition.')).toBeInTheDocument()
  })

  it('critère 5 : renommer `statut` en `etat` : avertissement listant la condition qui cite `statut`', () => {
    expect(citedFields('$.statut == "x" || $.a.b')).toEqual(['statut', 'a'])
    const props = MODEL.properties as Record<string, Record<string, unknown>>
    const renamed: RefModel = { ...MODEL, properties: { code: props.code, etat: props.statut, date_decommissionnement: props.date_decommissionnement } }
    const settings = { date_decommissionnement: { condition: OBSOLETE } }
    expect(staleCitations(settings, Object.keys(renamed.properties as object))).toEqual([{ property: 'date_decommissionnement', cited: ['statut'] }])
    render(<Harness name="etat" model={renamed} initial={settings} />)
    const note = screen.getByRole('note')
    expect(note).toHaveTextContent('Des conditions citent une propriété qui n’existe plus')
    expect(note).toHaveTextContent('« date_decommissionnement » cite statut')
  })
})
