import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ValuesTab } from '../referentiels/ValuesTab'
import type { RefModel } from '../referentiels/modelRules'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { CompactValue, GridValue, kindKeyOf, registerKind, unregisterKind } from './valueKinds'
import type { KindProps } from './valueKinds'

// Ticket 5b64404c : le registre des rendus de valeurs, une variante « grille » pour les
// property grids et une variante « compacte » pour les listes.

function TestGrid({ value }: KindProps) {
  return <span data-testid="grille">{`grille ${String(value)}`}</span>
}
function TestCompact({ value }: KindProps) {
  return <span data-testid="compact" title={String(value)}>{`compact ${String(value)}`}</span>
}
function TestEdit({ value, label, onChange }: KindProps & { label: string; onChange: (next: unknown) => void }) {
  return <input aria-label={`édition ${label}`} value={String(value ?? '')} onChange={(e) => onChange(e.target.value)} />
}

const MODEL: RefModel = {
  title: 'Essais',
  type: 'object',
  'x-key': ['code'],
  required: ['code'],
  properties: { code: { type: 'string' }, motif: { type: 'string', format: 'essai' }, actif: { type: 'boolean' } },
}

afterEach(() => {
  unregisterKind('essai')
  unregisterKind('jauge-essai')
  vi.unstubAllGlobals()
})

describe('Registre des rendus de valeurs (ticket 5b64404c)', () => {
  it('le genre : contrôle réglé, sinon format enregistré, sinon contrôle déduit', () => {
    registerKind('essai', { Grid: TestGrid, Compact: TestCompact })
    registerKind('jauge-essai', { Grid: TestGrid, Compact: TestCompact })
    expect(kindKeyOf({ type: 'string', format: 'essai' })).toBe('essai')
    expect(kindKeyOf({ type: 'string', format: 'essai' }, { controle: 'jauge-essai' })).toBe('jauge-essai')
    // Un contrôle réglé mais inconnu du registre : on passe au format, puis au type.
    expect(kindKeyOf({ type: 'integer' }, { controle: 'inconnu' })).toBe('number')
    // Un format sans genre enregistré : le contrôle déduit ; `email` a le sien (ticket 39c5e8f0).
    expect(kindKeyOf({ type: 'string', format: 'hostname' })).toBe('text')
    expect(kindKeyOf({ type: 'string', format: 'email' })).toBe('email')
    expect(kindKeyOf({ type: 'boolean' })).toBe('switch')
  })

  it('genres de départ : rendu compact identique au texte d’avant ; genre inconnu : texte, sans erreur', () => {
    render(
      <>
        <CompactValue schema={{ type: 'boolean' }} value={true} />
        <span>|</span>
        <CompactValue schema={{ type: 'string', enum: ['a'] }} value="a" />
        <span>|</span>
        <GridValue schema={{ type: 'mystere' }} value="brut" />
      </>,
    )
    expect(document.body.textContent).toBe('true|a|brut')
  })

  it('un genre de test s’affiche dans la grille (variante grille) et le champ du genre sert à l’édition', async () => {
    registerKind('essai', { Grid: TestGrid, Compact: TestCompact, Edit: TestEdit })
    const onChange = vi.fn()
    render(
      <PropertySheet
        schema={MODEL}
        uischema={sheetUiSchema([{ label: null, names: ['code', 'motif'] }])}
        data={{ code: 'A', motif: 'm1' }}
        saved={{ code: 'A', motif: 'm1' }}
        readOnly={false}
        label="Valeur"
        onChange={onChange}
      />,
    )
    expect(screen.getByTestId('grille')).toHaveTextContent('grille m1')
    await userEvent.setup().click(screen.getByTestId('grille'))
    expect(screen.getByRole('textbox', { name: 'édition motif' })).toHaveValue('m1')
  })

  it('le contrôle réglé dans le fichier d’extension choisit le rendu de la grille', () => {
    registerKind('jauge-essai', { Grid: TestGrid, Compact: TestCompact })
    render(
      <PropertySheet
        schema={{ type: 'object', properties: { code: { type: 'string' } } }}
        uischema={sheetUiSchema([{ label: null, names: ['code'] }])}
        data={{ code: 'Z' }}
        saved={{ code: 'Z' }}
        readOnly
        label="Valeur"
        onChange={() => undefined}
        settings={{ code: { controle: 'jauge-essai' } }}
      />,
    )
    expect(screen.getByTestId('grille')).toHaveTextContent('grille Z')
  })

  it('le même genre s’affiche dans la table des valeurs d’un référentiel (variante compacte)', async () => {
    registerKind('essai', { Grid: TestGrid, Compact: TestCompact })
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: true,
          status: 200,
          text: () => Promise.resolve(JSON.stringify({ values: [{ code: 'A', motif: 'm1', actif: false }], count: 1 })),
        }),
      ),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ValuesTab spaceId="s1" branchId="b1" name="essais" model={MODEL} readOnly onErrorCount={() => undefined} />
      </QueryClientProvider>,
    )
    const cell = await screen.findByTestId('compact')
    expect(cell).toHaveTextContent('compact m1')
    expect(cell).toHaveAttribute('title', 'm1')
    // Les autres colonnes gardent leur texte d'avant.
    expect(cell.closest('tr')).toHaveTextContent('false')
  })
})
