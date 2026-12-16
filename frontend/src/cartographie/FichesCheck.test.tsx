import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { FichesCheck } from './FichesCheck'

// Epic bc81f597, ticket 79eb7c44 : le contrôle des fiches (sur la branche publiée, sans
// rien écrire) et « Tout régénérer » (dans le brouillon de la personne), depuis l'onglet
// d'un type ou depuis la fiche de l'espace. Le serveur est simulé.

interface Call {
  method: string
  path: string
  body?: unknown
}

const TOTAL_ZERO = { a_jour: 0, differentes: 0, manquantes: 0, en_trop: 0 }

function serve(answers: { check?: unknown; regenerate?: unknown; types?: unknown }, calls: Call[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      let answer: unknown = {}
      if (path.includes('/fiches/controle')) answer = answers.check
      else if (path.endsWith('/fiches/regeneration')) answer = answers.regenerate
      else if (path.endsWith('/cartographie/types')) answer = answers.types
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(answer)) })
    }),
  )
}

function renderCheck(props: { typeSlug?: string; readOnly?: boolean } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <FichesCheck spaceId="s1" branchId="b1" typeSlug={props.typeSlug} readOnly={props.readOnly ?? false} />
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('Contrôle des fiches et « Tout régénérer » (ticket 79eb7c44)', () => {
  it('le contrôle se lance à la demande, pour le type, et rend les comptes par gabarit', async () => {
    const calls: Call[] = []
    serve(
      {
        check: {
          gabarits: [
            { type: 'application', gabarit: 'indexation', a_jour: 1, differentes: 1, manquantes: 1, en_trop: 0 },
            { type: 'application', gabarit: 'resume', a_jour: 3, differentes: 0, manquantes: 0, en_trop: 2 },
          ],
          total: { a_jour: 4, differentes: 1, manquantes: 1, en_trop: 2 },
        },
      },
      calls,
    )
    const user = userEvent.setup()
    renderCheck({ typeSlug: 'application' })
    expect(calls).toEqual([])
    await user.click(screen.getByRole('button', { name: 'Contrôler les fiches' }))
    const table = await screen.findByRole('table', { name: 'Fiches par gabarit' })
    expect(calls[0]).toMatchObject({ method: 'GET' })
    expect(calls[0].path).toMatch(/\/api\/spaces\/s1\/branches\/b1\/cartographie\/fiches\/controle\?type=application$/)
    const rows = within(table).getAllByRole('row')
    expect(rows.map((r) => r.textContent)).toEqual([
      'GabaritÀ jourDifférentesManquantesEn trop',
      'indexation1110',
      'resume3002',
    ])
    expect(screen.getByText('4 fiches ne correspondent plus à la branche publiée.')).toBeInTheDocument()
  })

  it('tout est à jour : dit en une phrase ; sans gabarit : dit aussi', async () => {
    const calls: Call[] = []
    serve(
      {
        check: {
          gabarits: [{ type: 'application', gabarit: 'indexation', a_jour: 3, differentes: 0, manquantes: 0, en_trop: 0 }],
          total: { ...TOTAL_ZERO, a_jour: 3 },
        },
      },
      calls,
    )
    const user = userEvent.setup()
    renderCheck({ typeSlug: 'application' })
    await user.click(screen.getByRole('button', { name: 'Contrôler les fiches' }))
    expect(await screen.findByText('Les 3 fiches sont à jour.')).toBeInTheDocument()
    vi.unstubAllGlobals()
    serve({ check: { gabarits: [], total: TOTAL_ZERO } }, calls)
    await user.click(screen.getByRole('button', { name: 'Contrôler les fiches' }))
    expect(await screen.findByText('Aucun gabarit ne produit de fiche.')).toBeInTheDocument()
  })

  it('« Tout régénérer » corrige le brouillon et le dit ; relancé sans écart, rien à corriger', async () => {
    const calls: Call[] = []
    serve(
      {
        regenerate: {
          ecrites: ['cartographie/generated/application/paiement.indexation.gab.md'],
          supprimees: ['cartographie/generated/application/fantome.indexation.gab.md'],
          revision: 'r2',
        },
      },
      calls,
    )
    const user = userEvent.setup()
    renderCheck({ typeSlug: 'application' })
    await user.click(screen.getByRole('button', { name: 'Tout régénérer' }))
    expect(
      await screen.findByText(
        'Fiches corrigées dans votre brouillon : 1 écrite, 1 supprimée. Elles partiront à votre prochaine publication.',
      ),
    ).toBeInTheDocument()
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.path).toMatch(/\/cartographie\/fiches\/regeneration$/)
    expect(post?.body).toEqual({ type: 'application' })
    vi.unstubAllGlobals()
    serve({ regenerate: { ecrites: [], supprimees: [], revision: null } }, calls)
    await user.click(screen.getByRole('button', { name: 'Tout régénérer' }))
    expect(await screen.findByText('Rien à corriger : votre brouillon porte déjà les fiches recalculées.')).toBeInTheDocument()
  })

  it('sans droit d’écriture : le contrôle se lance, « Tout régénérer » n’est pas proposé', async () => {
    const calls: Call[] = []
    serve({ check: { gabarits: [], total: TOTAL_ZERO } }, calls)
    const user = userEvent.setup()
    renderCheck({ typeSlug: 'application', readOnly: true })
    expect(screen.queryByRole('button', { name: 'Tout régénérer' })).toBeNull()
    expect(screen.getByText('« Tout régénérer » demande le droit de modifier la cartographie.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Contrôler les fiches' }))
    expect(await screen.findByText('Aucun gabarit ne produit de fiche.')).toBeInTheDocument()
  })

  it('portée de l’espace : tous les types, avec la colonne du type ; un refus est dit', async () => {
    const calls: Call[] = []
    serve(
      {
        check: {
          gabarits: [
            { type: 'application', gabarit: 'indexation', a_jour: 3, differentes: 0, manquantes: 0, en_trop: 0 },
            { type: 'flux', gabarit: 'liens', a_jour: 0, differentes: 0, manquantes: 2, en_trop: 0 },
          ],
          total: { a_jour: 3, differentes: 0, manquantes: 2, en_trop: 0 },
        },
        regenerate: { ecrites: [], supprimees: [], revision: null },
      },
      calls,
    )
    const user = userEvent.setup()
    renderCheck()
    await user.click(screen.getByRole('button', { name: 'Contrôler les fiches' }))
    const table = await screen.findByRole('table', { name: 'Fiches par gabarit' })
    expect(calls[0].path).toMatch(/\/cartographie\/fiches\/controle$/)
    expect(within(table).getAllByRole('row').map((r) => r.textContent)).toEqual([
      'TypeGabaritÀ jourDifférentesManquantesEn trop',
      'applicationindexation3000',
      'fluxliens0020',
    ])
    await user.click(screen.getByRole('button', { name: 'Tout régénérer' }))
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ type: null })
  })

  it('une fiche qui ne se calcule pas : le refus nomme l’objet et le gabarit', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 409,
          text: () =>
            Promise.resolve(
              JSON.stringify({
                error: 'carto_fiche_failed',
                error_args: { objet: 'Paiement', ref: 'application/PAIEMENT', gabarit: 'indexation', cause: 'titre introuvable' },
              }),
            ),
        }),
      ),
    )
    const user = userEvent.setup()
    renderCheck({ typeSlug: 'application' })
    await user.click(screen.getByRole('button', { name: 'Contrôler les fiches' }))
    expect(
      await screen.findByText(
        'La fiche « indexation » de l’objet « Paiement » (application/PAIEMENT) n’a pas pu être calculée : titre introuvable.',
      ),
    ).toBeInTheDocument()
  })

  it('« Tout régénérer » dit les types ignorés par leur titre, faute du droit de les modifier (ticket 3 bis)', async () => {
    const calls: Call[] = []
    serve(
      {
        regenerate: { ecrites: [], supprimees: [], types_refuses: ['livre'], revision: null },
        types: { readonly: false, types: [{ slug: 'livre', title: 'Livre' }, { slug: 'auteur', title: 'Auteur' }] },
      },
      calls,
    )
    const user = userEvent.setup()
    renderCheck()
    await user.click(screen.getByRole('button', { name: 'Tout régénérer' }))
    const text = await screen.findByText(/Types ignorés faute du droit de les modifier : Livre\./)
    expect(text).not.toHaveTextContent('livre')
  })

  it('types_refuses vide ou absent (ancien serveur) : aucun message, aucune lecture des types', async () => {
    const calls: Call[] = []
    serve({ regenerate: { ecrites: [], supprimees: [], types_refuses: [], revision: null } }, calls)
    const user = userEvent.setup()
    renderCheck()
    await user.click(screen.getByRole('button', { name: 'Tout régénérer' }))
    await screen.findByText(/Rien à corriger/)
    expect(screen.queryByText(/Types ignorés/)).not.toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith('/cartographie/types'))).toBe(false)
  })
})
