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
