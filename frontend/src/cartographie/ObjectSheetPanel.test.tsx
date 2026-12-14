import { render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ObjectSheetPanel } from './ObjectSheetPanel'

// Ticket dac3b05f (epic « Property grid - Badges colorés par valeur ») : le panneau de
// l'onglet « Objets » d'un type applique l'affichage réglé d'une propriété liée à un
// référentiel (icône et couleur par valeur), comme la fiche de l'objet. Scénario de Gael :
// type Application, `criticite` contrainte par le référentiel « criticite », étoile jaune
// devant « Gold ».

const BASE = '/api/spaces/s1/branches/b1/cartographie'
const STAR = 'M12 2l3 7h7l-6 4 2 7-6-4-6 4 2-7-6-4h7z'

function object(proprietes: Record<string, unknown>, properties: Record<string, unknown> = {}) {
  return {
    key: 'APP-LIBRAIRIE', type: 'application', ref: 'application/APP-LIBRAIRIE', type_title: 'Application', archimate: 'ApplicationComponent',
    name: 'Librairie', documentation: '', source: null, target: null, path: 'p',
    properties: { criticite: 'Gold', niveau: 'Silver', pays: 'FR', ...properties },
    schema: {
      type: 'object',
      properties: { criticite: { type: 'string' }, niveau: { type: 'string' }, pays: { type: 'string' } },
    },
    categories: { categories: [], properties: {} },
    proprietes,
    icones: { etoile: { label: 'Étoile', svg: STAR } },
    relations: { outgoing: [], incoming: [] }, dates: null, state: null, problems: [], models: [],
  }
}

const CHOICES = {
  slug: 'application',
  links: [
    {
      referentiel: 'criticite',
      proprietes: { criticite: 'code' },
      properties: ['criticite'],
      readable: true,
      truncated: false,
      labelled: false,
      choices: ['Bronze', 'Gold', 'Silver'].map((v) => ({ value: { criticite: v }, label: v, hint: '' })),
    },
    {
      // Un référentiel à label (`x-label`, ticket 16802124) : le label s'affiche.
      referentiel: 'niveaux',
      proprietes: { niveau: 'code' },
      properties: ['niveau'],
      readable: true,
      truncated: false,
      labelled: true,
      choices: [
        { value: { niveau: 'Gold' }, label: 'Or', hint: 'Gold' },
        { value: { niveau: 'Silver' }, label: 'Argent', hint: 'Silver' },
      ],
    },
    {
      // Sans affichage réglé : rien ne change.
      referentiel: 'pays',
      proprietes: { pays: 'code' },
      properties: ['pays'],
      readable: true,
      truncated: false,
      labelled: false,
      choices: [{ value: { pays: 'FR' }, label: 'FR', hint: 'France' }],
    },
  ],
}

const STARS = {
  valeurs: {
    Bronze: { icone: 'etoile', couleur: '#e67e22' },
    Gold: { icone: 'etoile', couleur: '#f1c40f' },
    Silver: { icone: 'etoile', couleur: '#d0d0d0' },
  },
}

function setup(detail: ReturnType<typeof object>) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = {}
      if (path === `${BASE}/objets/application/APP-LIBRAIRIE`) body = detail
      else if (path === `${BASE}/types/application/referentiels/valeurs`) body = CHOICES
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <ObjectSheetPanel spaceId="s1" branchId="b1" objectRef="application/APP-LIBRAIRIE" typeSlug="application" categories={null} writable />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function row(name: string): HTMLElement {
  return screen.getByText(name, { selector: '.pg-name, .pg-name *' }).closest('.pg-row') as HTMLElement
}

afterEach(() => vi.unstubAllGlobals())

describe('Panneau de l’onglet Objets : l’affichage réglé d’une propriété liée (ticket dac3b05f)', () => {
  it('icône + texte : l’étoile jaune devant « Gold », comme sur la fiche (critère 1)', async () => {
    setup(object({ criticite: { affichage: { rendu: 'icone_texte', ...STARS } } }))
    await waitFor(() => expect(within(row('criticite')).getByRole('img', { name: 'Étoile' })).toBeInTheDocument())
    const star = within(row('criticite')).getByRole('img', { name: 'Étoile' })
    expect(star).toHaveAttribute('fill', '#f1c40f')
    expect(row('criticite')).toHaveTextContent('Gold')
    // Toujours marquée « référentiel », sans erreur : elle se choisit sur la fiche.
    expect(row('criticite')).toHaveTextContent('référentiel')
    expect(screen.queryByText(/erreur/)).toBeNull()
  })

  it.each([
    ['badge', false],
    ['icone_badge', true],
  ])('rendu « %s » : la pastille de la couleur réglée (critère 2)', async (rendu, withIcon) => {
    setup(object({ criticite: { affichage: { rendu, ...STARS } } }))
    await waitFor(() => expect(row('criticite').querySelector('.pv-badge')).not.toBeNull())
    const badge = row('criticite').querySelector('.pv-badge') as HTMLElement
    expect(badge).toHaveTextContent('Gold')
    expect(badge.style.background || badge.style.backgroundColor).not.toBe('')
    expect(within(badge).queryByRole('img', { name: 'Étoile' }) !== null).toBe(withIcon)
  })

  it('valeur sans règle, propriété sans réglage : en texte seul, comme avant (critères 3 et 4)', async () => {
    setup(object({ criticite: { affichage: { rendu: 'icone_texte', valeurs: { Bronze: STARS.valeurs.Bronze } } } }))
    await waitFor(() => expect(row('criticite')).toHaveTextContent('Gold'))
    expect(within(row('criticite')).queryByRole('img')).toBeNull()
    expect(row('pays')).toHaveTextContent('FR')
    expect(row('pays')).not.toHaveTextContent('France')
    expect(within(row('pays')).queryByRole('img')).toBeNull()
  })

  it('référentiel à label : le label à la place de la clé, avec l’affichage réglé (critère 5)', async () => {
    setup(object({ niveau: { affichage: { rendu: 'icone_texte', ...STARS } } }))
    await waitFor(() => expect(within(row('niveau')).getByRole('img', { name: 'Étoile' })).toBeInTheDocument())
    expect(row('niveau')).toHaveTextContent('Argent')
    expect(row('niveau')).not.toHaveTextContent('Silver')
  })

  it('une valeur absente du référentiel reste lisible, sans erreur dans le panneau', async () => {
    setup(object({ criticite: { affichage: { rendu: 'icone_texte', ...STARS } } }, { criticite: 'Platine' }))
    await waitFor(() => expect(row('criticite')).toHaveTextContent('Platine'))
    expect(within(row('criticite')).queryByRole('img')).toBeNull()
    expect(screen.queryByText(/erreur/)).toBeNull()
  })
})
