import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ModelInspector } from '../referentiels/ModelInspector'
import { ValuesTab } from '../referentiels/ValuesTab'
import type { RefModel } from '../referentiels/modelRules'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'

// Ticket 77e13556 : l'aide d'une propriété — la `description` du JSON Schema, saisie dans
// l'Inspecteur, montrée par une icône ⓘ dans les grilles et les en-têtes de colonne.

const HELP = 'Niveau de risque métier, de 1 (faible) à 5 (critique)'
const MODEL: RefModel = {
  title: 'Applications',
  type: 'object',
  'x-key': ['code'],
  required: ['code'],
  properties: { code: { type: 'string' }, criticite: { type: 'integer', description: HELP } },
}
const BARE: RefModel = { ...MODEL, properties: { code: { type: 'string' }, criticite: { type: 'integer' } } }

afterEach(() => {
  vi.unstubAllGlobals()
})

function Sheet({ model = MODEL, readOnly = false }: { model?: RefModel; readOnly?: boolean }) {
  const [data, setData] = useState<Record<string, unknown>>({ code: 'A1', criticite: 4 })
  return (
    <PropertySheet
      schema={model}
      uischema={sheetUiSchema([{ label: null, names: ['code', 'criticite'] }])}
      data={data}
      saved={{ code: 'A1', criticite: 4 }}
      readOnly={readOnly}
      label="Fiche"
      onChange={setData}
    />
  )
}

/** L'Inspecteur d'un modèle de référentiel, qui applique ses réglages au modèle. */
function Inspector({ initial, onModel, onInvalid = () => undefined }: { initial: RefModel; onModel: (m: RefModel) => void; onInvalid?: (v: boolean) => void }) {
  const [model, setModel] = useState(initial)
  return (
    <ModelInspector
      model={model}
      saved={initial}
      name="criticite"
      readOnly={false}
      onApply={(next) => {
        setModel(next)
        onModel(next)
      }}
      onInvalid={onInvalid}
      settings={{}}
      savedSettings={{}}
      onSettings={() => undefined}
    />
  )
}

describe('Aide d’une propriété (ticket 77e13556)', () => {
  it('critère 1 : la fiche montre ⓘ ; l’aide au survol et au focus clavier, Échap la referme', async () => {
    render(<Sheet readOnly />)
    const icon = screen.getByRole('button', { name: 'Aide : criticite' })
    expect(icon).toHaveAccessibleDescription(HELP)
    const tip = screen.getByRole('tooltip', { hidden: true })
    expect(tip).not.toBeVisible()
    fireEvent.mouseEnter(icon)
    expect(screen.getByRole('tooltip')).toHaveTextContent(HELP)
    fireEvent.mouseLeave(icon)
    expect(tip).not.toBeVisible()
    // Au clavier : Tab jusqu'à l'icône, puis Échap.
    const user = userEvent.setup()
    await user.tab()
    while (document.activeElement !== icon) await user.tab()
    expect(screen.getByRole('tooltip')).toHaveTextContent(HELP)
    await user.keyboard('{Escape}')
    expect(tip).not.toBeVisible()
    // Sans aide : pas d'icône.
    expect(screen.queryByRole('button', { name: 'Aide : code' })).toBeNull()
  })

  it('critère 2 : en édition, l’aide en clair sous le champ', async () => {
    render(<Sheet />)
    await userEvent.setup().click(screen.getByRole('button', { name: 'Modifier criticite' }))
    expect(screen.getByText(HELP, { selector: '.pg-hint' })).toBeInTheDocument()
  })

  it('critères 1, 3 et 4 : l’Inspecteur écrit `description`, l’efface, refuse 301 caractères', async () => {
    const onModel = vi.fn()
    const onInvalid = vi.fn()
    render(<Inspector initial={BARE} onModel={onModel} onInvalid={onInvalid} />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier Aide' }))
    await user.type(screen.getByRole('textbox', { name: 'Aide' }), `${HELP}{Enter}`)
    expect(onModel.mock.lastCall?.[0].properties.criticite).toEqual({ type: 'integer', description: HELP })
    await user.click(screen.getByRole('button', { name: 'Modifier Aide' }))
    await user.clear(screen.getByRole('textbox', { name: 'Aide' }))
    await user.keyboard('{Enter}')
    expect(onModel.mock.lastCall?.[0].properties.criticite).toEqual({ type: 'integer' })
    await user.click(screen.getByRole('button', { name: 'Modifier Aide' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Aide' }), { target: { value: 'x'.repeat(301) } })
    expect(screen.getByText('L’aide fait 300 caractères au plus.')).toBeInTheDocument()
    expect(onInvalid).toHaveBeenLastCalledWith(true)
  })

  it('critère 5 : une `description` déjà écrite (YAML, éditeur visuel) s’affiche dans l’Inspecteur', () => {
    render(<Inspector initial={MODEL} onModel={() => undefined} />)
    expect(screen.getByTestId('pg-row-description')).toHaveTextContent(HELP)
  })

  it('critère 6 : sur un référentiel, ⓘ dans l’en-tête de colonne et dans le panneau de valeur', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ values: [{ code: 'A1', criticite: 4 }], count: 1 })) }),
      ),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ValuesTab spaceId="s1" branchId="b1" name="apps" model={MODEL} readOnly onErrorCount={() => undefined} />
      </QueryClientProvider>,
    )
    const header = (await screen.findAllByRole('columnheader'))[1]
    expect(within(header).getByRole('button', { name: 'Aide : criticite' })).toHaveAccessibleDescription(HELP)
    expect(within(screen.getAllByRole('columnheader')[0]).queryByRole('button', { name: /Aide/ })).toBeNull()
    await userEvent.setup().click(screen.getByRole('cell', { name: 'A1' }))
    expect(screen.getAllByRole('button', { name: 'Aide : criticite' })).toHaveLength(2)
  })
})
