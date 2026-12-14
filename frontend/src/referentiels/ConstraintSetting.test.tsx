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
// (le cas d'exemple : Clients › Subscriptions › Plan, contraint par Prestations).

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
      Subscriptions: { type: 'array', items: { type: 'object', properties: { Numero: { type: 'string' }, Plan: type } } },
    },
  }
}

const REFERENTIELS: ReferentielSummary[] = [
  { name: 'prestations', title: 'Prestations', key: ['code'], unpublished: false },
  { name: 'succursales', title: 'Succursales', key: ['pays', 'succursale'], unpublished: false },
  { name: 'clients', title: 'Clients', key: ['code'], unpublished: false },
  { name: 'casse', error: 'referentiel_unreadable', unpublished: false },
]

const typeOf = (model: RefModel) =>
  (((model.properties as Record<string, Record<string, unknown>>).Subscriptions.items as Record<string, unknown>).properties as Record<
    string,
    Record<string, unknown>
  >).Plan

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
    const onApply = show(clients({ type: 'string' }), ['Subscriptions', 'Plan'])
    const section = screen.getByRole('region', { name: 'Contrainte du champ Subscriptions › Plan' })
    const select = within(section).getByRole('combobox', { name: 'Contrainte' })
    // Succursales (clé composée) et un référentiel illisible ne sont pas proposés.
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Aucune', 'Clients', 'Prestations'])
    await userEvent.setup().selectOptions(select, 'Prestations')
    const next = onApply.mock.calls.at(-1)![0] as RefModel
    expect(typeOf(next)).toEqual({ type: 'string', 'x-referentiel': 'prestations' })
    // Rien d'autre ne bouge : la clé, ni le champ voisin.
    expect(next['x-key']).toEqual(['code'])
    expect(((next.properties as Record<string, Record<string, unknown>>).Subscriptions.items as { properties: Record<string, unknown> }).properties.Numero).toEqual({
      type: 'string',
    })
  })

  it('le réglage enregistré se montre, « modifié » quand il diffère ; « Aucune » le retire', async () => {
    const model = clients({ type: 'string', 'x-referentiel': 'prestations' })
    const onApply = show(model, ['Subscriptions', 'Plan'], vi.fn(), clients({ type: 'string' }))
    const select = screen.getByRole('combobox', { name: 'Contrainte' })
    expect(select).toHaveDisplayValue('Prestations')
    expect(screen.getByTestId('ref-constraint-row')).toHaveClass('modified')
    await userEvent.setup().selectOptions(select, 'Aucune')
    expect(typeOf(onApply.mock.calls.at(-1)![0] as RefModel)).toEqual({ type: 'string' })
  })

  it('un champ avec une enum : le choix attend qu’on la retire (critère 6)', () => {
    show(clients({ type: 'string', enum: ['Base', 'Premium'] }), ['Subscriptions', 'Plan'])
    expect(screen.getByRole('combobox', { name: 'Contrainte' })).toBeDisabled()
    expect(screen.getByText('Ce champ a une liste de valeurs (enum) : retirez-la pour le contraindre par un référentiel.')).toBeInTheDocument()
  })

  it('écrit à la main vers un référentiel à clé composée : montré tel quel (critère 7)', () => {
    show(clients({ type: 'string', 'x-referentiel': 'succursales' }), ['Subscriptions', 'Plan'])
    expect(screen.getByRole('combobox', { name: 'Contrainte' })).toHaveDisplayValue('succursales (introuvable ou à clé composée)')
  })

  it('une liste d’objets elle-même n’a pas de contrainte ; un champ de premier niveau, si', () => {
    show(clients({ type: 'string' }), ['Subscriptions'])
    expect(screen.queryByRole('combobox', { name: 'Contrainte' })).not.toBeInTheDocument()
  })

  it('un champ de premier niveau simple a le réglage', () => {
    show(clients({ type: 'string' }), ['code'])
    expect(screen.getByRole('region', { name: 'Contrainte du champ code' })).toBeInTheDocument()
  })
})

describe('Éditeur visuel : un champ des éléments d’une liste se choisit (ticket f3363062)', () => {
  it('déplier Subscriptions puis cliquer Plan désigne Subscriptions › Plan ; la carte de Plan porte le trait', async () => {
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
    const head = screen.getAllByText('Subscriptions')[0].closest('[data-jsonjoy-slot="field-header"]') as HTMLElement
    await user.click(within(head).getAllByRole('button')[0])
    expect(onPickPath).toHaveBeenLastCalledWith(['Subscriptions'])
    await user.click((await screen.findAllByText('Plan'))[0])
    expect(onPickPath).toHaveBeenLastCalledWith(['Subscriptions', 'Plan'])
    // La sélection de premier niveau (autres réglages de l'Inspecteur) reste Subscriptions.
    expect(onPick).toHaveBeenLastCalledWith('Subscriptions')
    rerender(<SchemaEditor {...props} picked="Subscriptions" pickedPath={['Subscriptions', 'Plan']} />)
    const marked = document.querySelectorAll(`[${PICKED_ATTRIBUTE}]`)
    expect(marked).toHaveLength(1)
    expect(marked[0]).not.toHaveTextContent('Numero')
  })
})
