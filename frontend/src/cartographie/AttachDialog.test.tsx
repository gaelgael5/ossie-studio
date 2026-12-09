import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { AttachDialog } from './AttachDialog'
import type { CartoAttachAdmitted, CartoBpmnObject } from '../apiClient'

// Ticket 3a4044cb : la fenêtre « Rattacher » montre les types admis, même vides, et
// crée un objet sur place.

const ROLE: CartoAttachAdmitted = {
  archimate: [{ name: 'BusinessRole', label: 'Rôle métier' }],
  types: [
    { slug: 'role', title: 'Rôle', archimate: 'BusinessRole' },
    { slug: 'role-externe', title: 'Rôle externe', archimate: 'BusinessRole' },
  ],
}

function setup(
  choices: CartoBpmnObject[],
  admitted: CartoAttachAdmitted,
  after: CartoBpmnObject[] = choices,
  status = 201,
  kindRights: unknown = {},
  current?: { cle: string; type?: string },
) {
  const posts: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      if (init?.method === 'POST') posts.push(JSON.parse(String(init.body)))
      // Droit « créer » par type (ticket e33f145d) : sans réglage, il suit la session.
      if (path === '/api/session') {
        const session = { authenticated: true, capabilities: ['cartographie:read', 'cartographie:write'] }
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(session)) })
      }
      if (path === '/api/spaces/S/kind-rights') {
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(kindRights)) })
      }
      const body = status >= 400 ? { error: 'carto_object_exists', error_args: { key: 'X' } } : {}
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const onChoose = vi.fn()
  const reload = vi.fn(() => Promise.resolve(after))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <AttachDialog
          spaceId="S"
          branchId="B"
          choices={choices}
          admitted={admitted}
          current={current}
          canCreate
          reload={reload}
          onChoose={onChoose}
          onCancel={() => undefined}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { posts, onChoose, reload }
}

afterEach(() => vi.unstubAllGlobals())

describe('Fenêtre « Rattacher »', () => {
  it('aucun rôle : chaque type admis apparaît, vide, avec ce que l’élément attend', () => {
    setup([], ROLE)
    const dialog = screen.getByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    expect(dialog).toHaveTextContent('Cet élément se rattache à un objet de type Rôle métier.')
    const group = within(dialog).getByRole('region', { name: 'Rôle externe' })
    expect(group).toHaveTextContent('Rôle métier · 0 objet')
    expect(group).toHaveTextContent('Aucun objet de ce type pour l’instant.')
    expect(within(dialog).getByRole('button', { name: 'Rattacher' })).toBeDisabled()
  })

  it('sans droit « créer » sur les types admis : « + Nouveau » est grisé avec la raison (e33f145d)', async () => {
    setup([], ROLE, [], 201, {
      defaults: { 'cartographie-objet': ['view', 'create'] },
      kinds: { 'cartographie-objet:role': ['view'], 'cartographie-objet:role-externe': [] },
    })
    const button = screen.getByRole('button', { name: '+ Nouveau : Rôle métier' })
    await waitFor(() => expect(button).toBeDisabled())
    expect(button).toHaveAttribute('title', 'Votre profil ne permet pas de créer ce type.')
  })

  it('« + Nouveau » : le nom d’abord, la clé en découle ; l’objet créé est aussitôt rattaché', async () => {
    const made = { cle: 'SERVICE-DES-VENTES', nom: 'Service des ventes', type: 'role-externe' }
    const { posts, onChoose, reload } = setup([], ROLE, [made])
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Nouveau : Rôle métier' }))
    await user.selectOptions(screen.getByRole('combobox', { name: 'Type' }), 'role-externe')
    await user.type(screen.getByRole('textbox', { name: 'Nom' }), 'Service des ventes')
    expect(screen.getByRole('textbox', { name: 'Clé' })).toHaveValue('SERVICE-DES-VENTES')
    await user.click(screen.getByRole('button', { name: 'Créer et rattacher' }))
    await waitFor(() => expect(onChoose).toHaveBeenCalledWith(made))
    expect(posts).toEqual([
      { key: 'SERVICE-DES-VENTES', type: 'role-externe', name: 'Service des ventes', documentation: '', properties: {} },
    ])
    expect(reload).toHaveBeenCalled()
  })

  it('clé déjà prise dans le type : refusée avant l’envoi', async () => {
    setup([{ cle: 'VENDEUR', nom: 'Vendeur', type: 'role' }], ROLE)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Nouveau : Rôle métier' }))
    const key = screen.getByRole('textbox', { name: 'Clé' })
    await user.type(key, 'VENDEUR')
    expect(screen.getByText('Cette clé est déjà prise dans ce type.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Créer et rattacher' })).toBeDisabled()
  })

  it('aucun type bâti sur le type attendu : la fenêtre le dit et renvoie aux types', () => {
    setup([], { archimate: ROLE.archimate, types: [] })
    expect(screen.getByText(/Aucun type de la cartographie ne repose encore sur Rôle métier/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Voir les types' })).toHaveAttribute('href', '/cartographie/types')
    expect(screen.queryByRole('button', { name: /Nouveau/ })).not.toBeInTheDocument()
  })

  it('DMN sans restriction (ticket 43d5f5f4) : « n’importe quel objet », sans énumérer les types', () => {
    setup([{ cle: 'APP-CRM', nom: 'CRM', type: 'application' }], {
      archimate: [{ name: 'ApplicationComponent', label: 'Composant applicatif' }],
      types: [{ slug: 'application', title: 'Application', archimate: 'ApplicationComponent' }],
      tous: true,
    })
    const dialog = screen.getByRole('dialog', { name: 'Rattacher l’élément à un objet' })
    expect(dialog).toHaveTextContent('Cet élément se rattache à n’importe quel objet de la cartographie.')
    expect(within(dialog).getByRole('option', { name: /CRM/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '+ Nouveau : Application' })).toBeInTheDocument()
  })
})

// Ticket 40834922 : une clé n'est unique que dans son type (ticket 421832ee) ; la fenêtre
// désigne un objet par son type et sa clé, du clic jusqu'à l'objet rendu à l'éditeur.
describe('Fenêtre « Rattacher » : deux objets de même clé et de types différents (ticket 40834922)', () => {
  const INTERNE = { cle: 'DUPONT', nom: 'Dupont (interne)', type: 'role' }
  const PRESTATAIRE = { cle: 'DUPONT', nom: 'Dupont (prestataire)', type: 'role-externe' }
  const selected = () => screen.getAllByRole('option').filter((o) => o.getAttribute('aria-selected') === 'true')

  it('cliquer le second surligne cette seule ligne, « Rattacher » rend le second (critère 1)', async () => {
    const { onChoose } = setup([INTERNE, PRESTATAIRE], ROLE)
    const user = userEvent.setup()
    await user.click(screen.getByRole('option', { name: /Dupont \(prestataire\)/ }))
    expect(selected()).toEqual([screen.getByRole('option', { name: /Dupont \(prestataire\)/ })])
    await user.click(screen.getByRole('button', { name: 'Rattacher' }))
    expect(onChoose).toHaveBeenCalledWith(PRESTATAIRE)
  })

  it('objet courant donné avec son type : seule sa ligne est présélectionnée (critère 2)', async () => {
    const { onChoose } = setup([INTERNE, PRESTATAIRE], ROLE, undefined, 201, {}, { cle: 'DUPONT', type: 'role-externe' })
    expect(selected()).toEqual([screen.getByRole('option', { name: /Dupont \(prestataire\)/ })])
    await userEvent.setup().click(screen.getByRole('button', { name: 'Rattacher' }))
    expect(onChoose).toHaveBeenCalledWith(PRESTATAIRE)
  })

  it('objet courant donné par sa clé seule, présente dans deux types : aucune ligne présélectionnée (critère 2)', () => {
    setup([INTERNE, PRESTATAIRE], ROLE, undefined, 201, {}, { cle: 'DUPONT' })
    expect(selected()).toEqual([])
    expect(screen.getByRole('button', { name: 'Rattacher' })).toBeDisabled()
  })

  it('objet courant donné avec un type absent de la liste : repli sur la clé seule si elle est unique', () => {
    setup([INTERNE, { cle: 'MARTIN', nom: 'Martin', type: 'role-externe' }], ROLE, undefined, 201, {}, { cle: 'DUPONT', type: 'autre-espace' })
    expect(selected()).toEqual([screen.getByRole('option', { name: /Dupont \(interne\)/ })])
  })

  it('objet courant posé depuis la boîte à outils BPMN sous la forme « type/CLÉ » : sa ligne est présélectionnée', () => {
    setup([INTERNE, PRESTATAIRE], ROLE, undefined, 201, {}, { cle: 'role-externe/DUPONT' })
    expect(selected()).toEqual([screen.getByRole('option', { name: /Dupont \(prestataire\)/ })])
  })

  it('objet courant donné par sa clé seule, sans collision : sa ligne est présélectionnée (critère 3)', () => {
    setup([INTERNE, { cle: 'MARTIN', nom: 'Martin', type: 'role-externe' }], ROLE, undefined, 201, {}, { cle: 'DUPONT' })
    expect(selected()).toEqual([screen.getByRole('option', { name: /Dupont \(interne\)/ })])
  })
})
