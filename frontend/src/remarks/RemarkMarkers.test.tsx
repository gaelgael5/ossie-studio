import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { RemarkDetail } from '../apiClient'
import { PropertySheet } from '../propertyGrid/PropertySheet'
import { sectionsOf, sheetUiSchema } from '../propertyGrid/uischema'
import { RemarksBadge } from './RemarksBadge'
import { RemarksPanel } from './RemarksPanel'
import { type RemarkTarget, RemarksProvider, useRemarkTarget, useRemarks } from './RemarksProvider'

// Marqueurs des remarques (epic « Remarques », ticket 2) : le badge de la fiche et la
// pastille des propriétés commentées dans la property grid.

vi.mock('../workspace', () => ({ useOptionalWorkspace: () => ({ spaceId: 's1' }) }))
const companion = vi.hoisted(() => ({ showTab: vi.fn() }))
vi.mock('../companion/CompanionProvider', () => ({
  useDockTab: () => undefined,
  useCompanion: () => ({ open: true, tab: 'remarks', showTab: companion.showTab, setOpen: vi.fn() }),
}))

const PATH = 'cartographie/objets/livre/liv-1.yaml'
const TARGET: RemarkTarget = {
  spaceId: 's1',
  branchId: 'b1',
  path: PATH,
  title: 'Un livre',
  properties: [
    { path: 'nom', label: 'Nom' },
    { path: 'proprietes.editeur', label: 'Éditeur' },
    { path: 'proprietes.adresse', label: 'Adresse' },
  ],
}

const SCHEMA = {
  type: 'object',
  properties: {
    editeur: { type: 'string', title: 'Éditeur' },
    collection: { type: 'string', title: 'Collection' },
    adresse: {
      type: 'object',
      title: 'Adresse',
      properties: { ville: { type: 'string', title: 'Ville' }, rue: { type: 'string', title: 'Rue' } },
    },
  },
}
const DATA = { editeur: 'Globex', collection: 'Poche', adresse: { ville: 'Lyon', rue: 'Rue A' } }

function remark(id: string, property_path: string | null, patch: Partial<RemarkDetail> = {}): RemarkDetail {
  return {
    id,
    space_id: 's1',
    path: PATH,
    property_path,
    visibility: 'public',
    author: { id: 'u-ana', label: 'Ana' },
    created_at: '2026-12-21T10:00:00+00:00',
    last_activity_at: '2026-12-21T10:00:00+00:00',
    resolved_at: null,
    orphaned_at: null,
    resolved_by: null,
    can_resolve: false,
    recipients: [],
    message_count: 1,
    text: `Texte ${id}`,
    messages: [],
    ...patch,
  }
}

const OPEN = [
  remark('r-objet', null),
  remark('r-editeur', 'proprietes.editeur'),
  remark('r-ville', 'proprietes.adresse.ville'),
  // Résolue (ticket 3) : ni badge ni pastille.
  remark('r-resolue', 'proprietes.collection', { resolved_at: '2026-12-21T12:00:00+00:00' }),
]

function setup({
  remarks = OPEN,
  caps = ['remarks:use'],
  hidden = [] as string[],
}: { remarks?: RemarkDetail[]; caps?: string[]; hidden?: string[] } = {}) {
  let stored = remarks
  const listCalls: string[] = []
  const reply = (body: unknown, status = 200) =>
    Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/session') return reply({ authenticated: true, bootstrap_required: false, user: null, capabilities: [] })
      if (url === '/api/spaces/s1/me') return reply({ capabilities: caps })
      if (url.startsWith('/api/spaces/s1/remarks/target')) return reply({ published: true, recipients: [] })
      if (url.startsWith('/api/spaces/s1/remarks?')) {
        listCalls.push(url)
        return reply({ remarks: stored })
      }
      if (url === '/api/spaces/s1/remarks' && method === 'POST') {
        const created = remark('r-neuve', 'proprietes.collection', { messages: [] })
        stored = [created, ...stored]
        return reply(created, 201)
      }
      if (url.startsWith('/api/spaces/s1/remarks/r-')) return reply(stored.find((r) => url.endsWith(r.id)) ?? remark('x', null))
      return reply({ error: 'not_found' }, 404)
    }),
  )
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  function Page() {
    useRemarkTarget(TARGET)
    return (
      <>
        <RemarksBadge path={PATH} />
        <PropertySheet
          schema={SCHEMA}
          uischema={sheetUiSchema(sectionsOf(SCHEMA, null, null, 'Sans catégorie'))}
          data={DATA}
          saved={DATA}
          readOnly
          label="Propriétés"
          onChange={() => undefined}
          visibility={{ hidden, errors: {}, unavailable: false }}
          remarkPath="proprietes"
        />
      </>
    )
  }
  // Comme le volet droit : l'onglet n'existe qu'avec le droit.
  function Dock() {
    return useRemarks()?.available ? <RemarksPanel /> : null
  }
  render(
    <QueryClientProvider client={client}>
      <RemarksProvider>
        <Page />
        <Dock />
      </RemarksProvider>
    </QueryClientProvider>,
  )
  return { listCalls, client }
}

const row = (path: string) => screen.getByTestId(`pg-row-${path}`)

afterEach(() => {
  vi.unstubAllGlobals()
  companion.showTab.mockReset()
})

describe('Marqueurs des remarques', () => {
  it('le badge compte les remarques ouvertes, une seule requête pour l’objet (critères 3, 8)', async () => {
    const { listCalls } = setup()
    const badge = await screen.findByRole('button', { name: '3 remarques ouvertes : afficher les remarques' })
    expect(badge).toHaveTextContent('3')
    // Une seule lecture, partagée par le badge, les pastilles et l'onglet.
    expect(listCalls).toEqual([`/api/spaces/s1/remarks?path=${encodeURIComponent(PATH)}`])
  })

  it('une pastille sur la propriété commentée, aucune sur les autres ni sur une remarque résolue (critères 1, 3)', async () => {
    setup()
    const dot = await within(row('editeur')).findByRole('button', { name: '1 remarque ouverte sur « editeur »' })
    expect(dot).toHaveTextContent('1')
    expect(within(row('collection')).queryByRole('button', { name: /remarque ouverte/ })).not.toBeInTheDocument()
  })

  it('propriété imbriquée : sur la ligne repliée, puis sur la bonne ligne une fois dépliée (critère 4)', async () => {
    setup()
    await within(row('adresse')).findByRole('button', { name: '1 remarque ouverte sur « adresse »' })
    fireEvent.click(within(row('adresse')).getByRole('button', { expanded: false }))
    await within(row('adresse.ville')).findByRole('button', { name: '1 remarque ouverte sur « ville »' })
    expect(within(row('adresse')).queryByRole('button', { name: /remarque ouverte/ })).not.toBeInTheDocument()
    expect(within(row('adresse.rue')).queryByRole('button', { name: /remarque ouverte/ })).not.toBeInTheDocument()
    // Le filtre nomme la propriété imbriquée par celle qui la contient.
    fireEvent.click(within(row('adresse.ville')).getByRole('button', { name: /remarque ouverte/ }))
    expect(await screen.findByText('Remarques sur : Adresse › ville')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Texte r-ville/ })).toBeInTheDocument()
  })

  it('propriété cachée par sa condition : pas de pastille, la remarque reste comptée (critère 5)', async () => {
    setup({ hidden: ['editeur'] })
    await screen.findByRole('button', { name: '3 remarques ouvertes : afficher les remarques' })
    expect(screen.queryByTestId('pg-row-editeur')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /sur « editeur »/ })).not.toBeInTheDocument()
  })

  it('aucune remarque ouverte : ni badge ni pastille (critère 1)', async () => {
    const { listCalls } = setup({ remarks: [OPEN[3]] })
    await waitFor(() => expect(listCalls).toHaveLength(1))
    expect(screen.queryByRole('button', { name: /remarques? ouvertes?/ })).not.toBeInTheDocument()
  })

  it('sans le droit : aucun marqueur, aucune lecture (critère 7)', async () => {
    const { listCalls } = setup({ caps: ['spaces:read'] })
    await screen.findByTestId('pg-row-editeur')
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.queryByRole('button', { name: /remarques? ouvertes?/ })).not.toBeInTheDocument()
    expect(listCalls).toEqual([])
  })

  it('un clic sur la pastille ouvre l’onglet filtré sur la propriété ; le badge, sur toutes', async () => {
    setup()
    fireEvent.click(await within(row('editeur')).findByRole('button', { name: /sur « editeur »/ }))
    expect(companion.showTab).toHaveBeenCalledWith('remarks')
    expect(await screen.findByText('Remarques sur : Éditeur')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Texte r-editeur/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Texte r-objet/ })).not.toBeInTheDocument()
    // La nouvelle remarque propose la propriété du filtre.
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle remarque' }))
    expect(within(screen.getByRole('form', { name: 'Nouvelle remarque' })).getByRole('combobox')).toHaveValue('proprietes.editeur')
    fireEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    fireEvent.click(screen.getByRole('button', { name: /3 remarques ouvertes/ }))
    await waitFor(() => expect(screen.queryByText('Remarques sur : Éditeur')).not.toBeInTheDocument())
    expect(screen.getByRole('button', { name: /Texte r-objet/ })).toBeInTheDocument()
  })

  it('poser une remarque met à jour badge et pastilles sans recharger (critère 6)', async () => {
    setup()
    await screen.findByRole('button', { name: /3 remarques ouvertes/ })
    fireEvent.click(screen.getByRole('button', { name: 'Nouvelle remarque' }))
    const form = screen.getByRole('form', { name: 'Nouvelle remarque' })
    fireEvent.change(within(form).getByRole('textbox', { name: 'Remarque' }), { target: { value: 'Neuf' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Poser la remarque' }))
    await screen.findByRole('button', { name: /4 remarques ouvertes/ })
    expect(await within(row('collection')).findByRole('button', { name: /sur « collection »/ })).toHaveTextContent('1')
  })
})
