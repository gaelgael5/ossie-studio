import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { ReferentielSummary } from '../apiClient'
import { ModelInspector } from './ModelInspector'
import SchemaEditor from './SchemaEditor'
import { PICKED_ATTRIBUTE } from './fieldPicker'
import type { RefModel } from './modelRules'

// Ticket f3363062 : le réglage « Contrainte » d'un champ de référentiel, à toute profondeur
// (le cas de Gael : Clients › Contracts › Type, contraint par Prestations).

vi.mock('./monaco', () => ({}))
vi.mock('./YamlEditor', () => ({
  default: ({ value }: { value: string }) => <textarea aria-label="Éditeur YAML" value={value} readOnly />,
}))

function clients(type: Record<string, unknown>): RefModel {
  return {
    title: 'Clients',
    type: 'object',
    'x-key': ['code'],
    required: ['code'],
    properties: {
      code: { type: 'string' },
      Contracts: { type: 'array', items: { type: 'object', properties: { Ref: { type: 'string' }, Type: type } } },
    },
  }
}

const REFERENTIELS: ReferentielSummary[] = [
  { name: 'prestations', title: 'Prestations', key: ['code'], unpublished: false },
  { name: 'sites', title: 'Sites', key: ['pays', 'site'], unpublished: false },
  { name: 'clients', title: 'Clients', key: ['code'], unpublished: false },
  { name: 'casse', error: 'referentiel_unreadable', unpublished: false },
]

const typeOf = (model: RefModel) =>
  (((model.properties as Record<string, Record<string, unknown>>).Contracts.items as Record<string, unknown>).properties as Record<
    string,
    Record<string, unknown>
  >).Type

function show(model: RefModel, path: string[], onApply = vi.fn(), saved: RefModel = model) {
  render(
    <ModelInspector
      model={model}
      saved={saved}
      name={path[0]}
      path={path}
      readOnly={false}
      onApply={onApply}
      onInvalid={() => undefined}
      referentiels={REFERENTIELS}
    />,
  )
  return onApply
}

describe('Inspecteur : contrainte d’un champ par un référentiel (ticket f3363062)', () => {
  it('un champ des éléments d’une liste : seuls les référentiels à clé simple, lui-même compris (critères 1, 7, 9)', async () => {
    const onApply = show(clients({ type: 'string' }), ['Contracts', 'Type'])
    const section = screen.getByRole('region', { name: 'Contrainte du champ Contracts › Type' })
    const select = within(section).getByRole('combobox', { name: 'Contrainte' })
    // Sites (clé composée) et un référentiel illisible ne sont pas proposés.
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Aucune', 'Clients', 'Prestations'])
    await userEvent.setup().selectOptions(select, 'Prestations')
    const next = onApply.mock.calls.at(-1)![0] as RefModel
    expect(typeOf(next)).toEqual({ type: 'string', 'x-referentiel': 'prestations' })
    // Rien d'autre ne bouge : la clé, ni le champ voisin.
    expect(next['x-key']).toEqual(['code'])
    expect(((next.properties as Record<string, Record<string, unknown>>).Contracts.items as { properties: Record<string, unknown> }).properties.Ref).toEqual({
      type: 'string',
    })
  })

  it('le réglage enregistré se montre, « modifié » quand il diffère ; « Aucune » le retire', async () => {
    const model = clients({ type: 'string', 'x-referentiel': 'prestations' })
    const onApply = show(model, ['Contracts', 'Type'], vi.fn(), clients({ type: 'string' }))
    const select = screen.getByRole('combobox', { name: 'Contrainte' })
    expect(select).toHaveDisplayValue('Prestations')
    expect(screen.getByTestId('ref-constraint-row')).toHaveClass('modified')
    await userEvent.setup().selectOptions(select, 'Aucune')
    expect(typeOf(onApply.mock.calls.at(-1)![0] as RefModel)).toEqual({ type: 'string' })
  })

  it('un champ avec une enum : le choix attend qu’on la retire (critère 6)', () => {
    show(clients({ type: 'string', enum: ['Delivery', 'Swap'] }), ['Contracts', 'Type'])
    expect(screen.getByRole('combobox', { name: 'Contrainte' })).toBeDisabled()
    expect(screen.getByText('Ce champ a une liste de valeurs (enum) : retirez-la pour le contraindre par un référentiel.')).toBeInTheDocument()
  })

  it('écrit à la main vers un référentiel à clé composée : montré tel quel (critère 7)', () => {
    show(clients({ type: 'string', 'x-referentiel': 'sites' }), ['Contracts', 'Type'])
    expect(screen.getByRole('combobox', { name: 'Contrainte' })).toHaveDisplayValue('sites (introuvable ou à clé composée)')
  })

  it('une liste d’objets elle-même n’a pas de contrainte ; un champ de premier niveau, si', () => {
    show(clients({ type: 'string' }), ['Contracts'])
    expect(screen.queryByRole('combobox', { name: 'Contrainte' })).not.toBeInTheDocument()
  })

  it('un champ de premier niveau simple a le réglage', () => {
    show(clients({ type: 'string' }), ['code'])
    expect(screen.getByRole('region', { name: 'Contrainte du champ code' })).toBeInTheDocument()
  })
})

describe('Éditeur visuel : un champ des éléments d’une liste se choisit (ticket f3363062)', () => {
  it('déplier Contracts puis cliquer Type désigne Contracts › Type ; la carte de Type porte le trait', async () => {
    const model = clients({ type: 'string', 'x-referentiel': 'prestations' })
    const onPick = vi.fn()
    const onPickPath = vi.fn()
    const props = {
      path: 'referentiels/clients/modele.schema.yaml',
      text: 'type: object',
      parsed: { ok: true as const, model },
      readOnly: false,
      onVisual: () => undefined,
      onYaml: () => undefined,
      inspector: <p>réglages</p>,
      onPick,
      onPickPath,
    }
    const { rerender } = render(<SchemaEditor {...props} />)
    const user = userEvent.setup()
    const head = screen.getAllByText('Contracts')[0].closest('[data-jsonjoy-slot="field-header"]') as HTMLElement
    await user.click(within(head).getAllByRole('button')[0])
    expect(onPickPath).toHaveBeenLastCalledWith(['Contracts'])
    await user.click((await screen.findAllByText('Type'))[0])
    expect(onPickPath).toHaveBeenLastCalledWith(['Contracts', 'Type'])
    // La sélection de premier niveau (autres réglages de l'Inspecteur) reste Contracts.
    expect(onPick).toHaveBeenLastCalledWith('Contracts')
    rerender(<SchemaEditor {...props} picked="Contracts" pickedPath={['Contracts', 'Type']} />)
    const marked = document.querySelectorAll(`[${PICKED_ATTRIBUTE}]`)
    expect(marked).toHaveLength(1)
    expect(marked[0]).not.toHaveTextContent('Ref')
  })
})
