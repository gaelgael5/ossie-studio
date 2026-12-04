import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PropertyValuesDialog } from './PropertyValuesDialog'

// Ticket 63337cf5 : compléter un référentiel existant avec les valeurs manquantes.

const BASE = '/api/spaces/s1/branches/b1'
const VALUES = `${BASE}/cartographie/types/application/proprietes/langage/valeurs`
const TARGETS = `${BASE}/cartographie/types/application/contraintes/cibles`
const LANGAGES = `${BASE}/referentiels/langages/valeurs`

const REFS = [
  { name: 'langages', title: 'Langages', key: [{ name: 'code', type: 'string', title: 'Code' }], error: null },
  { name: 'ports', title: 'Ports', key: [{ name: 'numero', type: 'integer', title: 'N°' }], error: null },
  {
    name: 'couples', title: 'Couples', error: null,
    key: [{ name: 'a', type: 'string', title: 'A' }, { name: 'b', type: 'string', title: 'B' }],
  },
  { name: 'interne', title: 'Interne', key: [{ name: 'code', type: 'string', title: 'Code' }], error: null, internal: true },
  {
    name: 'equipes', title: 'Équipes', key: [{ name: 'code', type: 'string', title: 'Code' }], error: null,
    required_others: ['responsable'],
  },
]

function setup(options: { stored?: Record<string, unknown>[]; refs?: unknown[]; addedMeanwhile?: string } = {}) {
  let stored = options.stored ?? [{ code: 'Java', libelle: 'Java' }]
  let reads = 0
  const puts: unknown[] = []
  const onCompleted = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      let body: unknown = {}
      if (path === VALUES) {
        body = { objects: 4, empty: 0, other: 0, values: [
          { value: 'Java', count: 2 }, { value: 'Python', count: 1 }, { value: 'Go', count: 1 },
        ] }
      } else if (path === TARGETS) body = { referentiels: options.refs ?? REFS, types: [], domains: [] }
      else if (path === LANGAGES && init?.method === 'PUT') {
        const sent = JSON.parse(String(init.body)) as { values: Record<string, unknown>[] }
        puts.push(sent)
        stored = sent.values
        body = { values: stored, count: stored.length, revision: null }
      } else if (path === LANGAGES) {
        reads += 1
        // Une valeur ajoutée par quelqu'un d'autre après la première lecture.
        if (options.addedMeanwhile && reads === 2) stored = [...stored, { code: options.addedMeanwhile }]
        body = { values: stored, count: stored.length }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PropertyValuesDialog
        spaceId="s1" branchId="b1" typeSlug="application" property="langage" propertyTitle="Langage"
        propertyType="string" canCreate onCreated={vi.fn()} onCompleted={onCompleted} onClose={vi.fn()}
      />
    </QueryClientProvider>,
  )
  return { puts, onCompleted }
}

afterEach(() => vi.unstubAllGlobals())

async function chooseLangages() {
  await userEvent.click(await screen.findByRole('radio', { name: 'Compléter un référentiel existant' }))
  const section = screen.getByRole('region', { name: 'Compléter un référentiel existant' })
  await userEvent.selectOptions(within(section).getByRole('combobox'), 'langages')
  return section
}

const states = () => screen.getAllByRole('row').slice(1).map((r) => r.textContent)

describe('Exhaustivité : compléter un référentiel existant (ticket 63337cf5)', () => {
  it('marque présente / à ajouter, ajoute les seules manquantes, sans doublon, et vise le référentiel', async () => {
    const { puts, onCompleted } = setup()
    const section = await chooseLangages()
    await waitFor(() => expect(states()).toEqual(['Java2présente', 'Python1à ajouter', 'Go1à ajouter']))
    expect(section).toHaveTextContent('1 déjà présente(s), 2 manquante(s)')
    await userEvent.click(within(section).getByRole('button', { name: 'Ajouter les valeurs manquantes (2)' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toEqual({ values: [{ code: 'Java', libelle: 'Java' }, { code: 'Python' }, { code: 'Go' }] })
    expect(onCompleted).toHaveBeenCalledWith('langages')
    expect(await within(section).findByText(/Ajouté au référentiel : Python, Go/)).toBeInTheDocument()
    // Rejouer : tout est présent, rien à ajouter.
    await waitFor(() =>
      expect(within(section).getByRole('button', { name: 'Ajouter les valeurs manquantes (0)' })).toBeDisabled(),
    )
  })

  it('référentiels proposés : clé simple du même type, ni interne ; obligatoires sans défaut : grisé avec la raison', async () => {
    setup()
    await userEvent.click(await screen.findByRole('radio', { name: 'Compléter un référentiel existant' }))
    const options = within(screen.getByRole('combobox')).getAllByRole('option')
    expect(options.map((o) => o.textContent)).toEqual([
      '— Choisir —',
      'Langages',
      'Équipes — d’autres propriétés obligatoires devraient être remplies',
    ])
    expect(options[2]).toBeDisabled()
  })

  it('toutes les valeurs cochées déjà présentes : bouton désactivé, « Rien à ajouter »', async () => {
    setup({ stored: [{ code: 'Java' }, { code: 'Python' }, { code: 'Go' }] })
    const section = await chooseLangages()
    expect(await within(section).findByText('Rien à ajouter.')).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: /Ajouter les valeurs manquantes/ })).toBeDisabled()
  })

  it('aucune valeur cochée : bouton désactivé', async () => {
    setup()
    const section = await chooseLangages()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Tout décocher' }))
    await waitFor(() => expect(within(section).getByRole('button', { name: /Ajouter les valeurs manquantes/ })).toBeDisabled())
  })

  it('aucun référentiel compatible : le choix « Compléter » est désactivé avec la raison', async () => {
    setup({ refs: REFS.slice(1, 4) })
    expect(await screen.findByRole('radio', { name: 'Compléter un référentiel existant' })).toBeDisabled()
    expect(screen.getByText(/Aucun référentiel existant n’a une clé d’une seule propriété/)).toBeInTheDocument()
  })

  it('le référentiel a changé depuis l’ouverture : rien de dupliqué, la fenêtre dit ce qui a été ajouté', async () => {
    const { puts } = setup({ addedMeanwhile: 'Go' })
    const section = await chooseLangages()
    await userEvent.click(await within(section).findByRole('button', { name: 'Ajouter les valeurs manquantes (2)' }))
    await waitFor(() => expect(puts).toHaveLength(1))
    expect(puts[0]).toEqual({ values: [{ code: 'Java', libelle: 'Java' }, { code: 'Go' }, { code: 'Python' }] })
    expect(await within(section).findByText(/Ajouté au référentiel : Python\./)).toBeInTheDocument()
  })

  it('« Sensible à la casse » décochée : un « java » du référentiel rend « Java » présente', async () => {
    setup({ stored: [{ code: 'java' }] })
    await userEvent.click(await screen.findByRole('checkbox', { name: 'Sensible à la casse' }))
    const section = await chooseLangages()
    await waitFor(() => expect(section).toHaveTextContent('1 déjà présente(s), 2 manquante(s)'))
  })
})
