import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AvroView } from '../apiClient'
import { ContratPage } from './ContratPage'
import cases from './avroReadable.cases.json'

// Lecture facile d'un contrat Avro sur la fiche (ticket docflow c25b606e). Exemple abstrait et
// inventé : « Contrat Avro de test ». Les vues sont celles que le serveur rend
// (`avroReadable.cases.json`, tenu à jour par `backend/tests/test_contrats_pdf_avro.py`).

const PROTOCOLE = cases.protocole_1_0 as AvroView
const SCHEMA_AVSC = cases.schema as AvroView
const RICHE = cases.riche as AvroView
const BASE = '/api/spaces/s1/branches/b1/contrats'
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const SCHEMA = {
  key: 'evenement', name: 'Evenement', operation: 'creerElement', format: 'json-schema', recognition: '',
  versions: [{ name: '1.0', file: 'schemas/evenement/1.0.json', url: '', fetched_at: '', available: true }],
  next_version: '1.1', problems: [], flows: [],
}
const DETAIL = {
  key: 'CTR-AVRO-TEST', name: 'Contrat Avro de test', format: 'avro', path: 'contrats/tests.ctr-avro-test.contrat.yaml',
  versions_deposited: 1, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [],
  operations: ['creerElement'], flows: [], flow_count: 0, tags: [], tag_vocabulary: [],
  versions: [{ name: '1.0', origin: 'deposited', file: 'versions/1.0.avpr', source: '', path: '', available: true, problems: [] }],
  document_list: [], schemas: [SCHEMA], schema_formats: ['json-schema'],
}
const VERSION = `${BASE}/CTR-AVRO-TEST/versions/1.0`
const TEXT = '{"protocol": "ProtocoleElements"}'

function setup(version: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = DETAIL
      if (path === '/api/session') body = { authenticated: true, capabilities: ['contrats:read'] }
      else if (path === VERSION) body = { name: '1.0', format: 'avro', file: 'versions/1.0.avpr', text: TEXT, readable: null, ...version }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-AVRO-TEST']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

async function open(): Promise<HTMLElement> {
  await userEvent.click(within(await screen.findByRole('region', { name: 'Versions' })).getByRole('button', { name: 'Afficher' }))
  return screen.findByLabelText('Lecture facile du contrat Avro')
}

describe('Lecture facile d’un contrat Avro sur la fiche (ticket c25b606e)', () => {
  it('montre le protocole, le message, les types ; l’onglet texte reste', async () => {
    setup({ view: PROTOCOLE, readable_error: null })
    const view = await open()
    expect(screen.getByRole('tab', { name: 'Lecture facile' })).toHaveAttribute('aria-selected', 'true')
    expect(within(view).getByText('Ce protocole propose 1 message.')).toBeInTheDocument()
    expect(within(view).getByText('ProtocoleElements')).toBeInTheDocument()
    expect(within(view).getByText('exemple.test')).toBeInTheDocument()

    const creer = within(view).getByRole('article', { name: 'creerElement' })
    expect(within(creer).getByText('Crée un élément.')).toBeInTheDocument()
    expect(within(creer).getByText('On envoie une demande, le service répond.')).toBeInTheDocument()
    const param = within(creer).getByText('element').closest('tr')!
    expect(within(param).getByRole('link', { name: 'Element' })).toHaveAttribute('href', '#avro-type-Element')
    expect(within(creer).getByText('Les erreurs possibles')).toBeInTheDocument()
    expect(within(creer).getByRole('link', { name: 'ErreurElement' })).toBeInTheDocument()
    // Les schémas complémentaires du message restent signalés sous lui.
    expect(within(creer).getByRole('button', { name: 'Voir le schéma complémentaire' })).toBeInTheDocument()

    const element = within(view).getByRole('article', { name: 'Element' })
    expect(within(element).getByText('exemple.test.Element')).toBeInTheDocument()
    const libelle = within(element).getByText('libelle').closest('tr')!
    expect(within(libelle).getByText('facultatif')).toBeInTheDocument()
    expect(within(libelle).getByText('null')).toBeInTheDocument()
    expect(within(libelle).getByText('nom')).toBeInTheDocument()
    const creeLe = within(element).getByText('creeLe').closest('tr')!
    expect(within(creeLe).getByText('timestamp-millis')).toBeInTheDocument()
    expect(within(creeLe).getByText('Horodatage (date et heure UTC), en millisecondes')).toBeInTheDocument()
    const statut = within(view).getByRole('article', { name: 'Statut' })
    expect(within(statut).getByText(/Valeurs permises/).closest('p')).toHaveTextContent('Valeurs permises : ACTIF, INACTIF')
    expect(within(statut).getByText(/Par défaut/).closest('p')).toHaveTextContent('Par défaut : ACTIF')

    await userEvent.click(screen.getByRole('tab', { name: 'Texte brut' }))
    expect(screen.queryByLabelText('Lecture facile du contrat Avro')).toBeNull()
    expect(await screen.findByText(/"protocol": "ProtocoleElements"/)).toBeInTheDocument()
  })

  it('un clic sur Element mène à sa description, dans la page', async () => {
    setup({ view: PROTOCOLE, readable_error: null })
    const view = await open()
    const creer = within(view).getByRole('article', { name: 'creerElement' })
    const link = within(within(creer).getByText('Ce que tu reçois').parentElement!).getByRole('link', { name: 'Element' })
    const target = within(view).getByRole('article', { name: 'Element' })
    expect(target).toHaveAttribute('id', 'avro-type-Element')
    await userEvent.click(link)
    expect(target).toHaveFocus()
  })

  it('la documentation est du texte : rien ne s’exécute ni ne se charge', async () => {
    setup({ view: PROTOCOLE, readable_error: null })
    const view = await open()
    expect(within(view).getByText(/Les échanges d'éléments de test\. <script>alert\(1\)<\/script>/)).toBeInTheDocument()
    expect(view.querySelector('script, img')).toBeNull()
  })

  it('un schéma .avsc montre ses types, sans messages', async () => {
    setup({ view: SCHEMA_AVSC, readable_error: null })
    const view = await open()
    expect(within(view).getByText('Ce schéma décrit 2 types, sans messages.')).toBeInTheDocument()
    expect(within(view).getByText('Type principal')).toBeInTheDocument()
    expect(within(view).queryByRole('region', { name: 'Les messages' })).toBeNull()
    expect(within(view).getByRole('article', { name: 'Statut' })).toBeInTheDocument()
  })

  it('liste chaînée, type non décrit, types logiques, tableaux, types fixes', async () => {
    setup({ view: RICHE, readable_error: null })
    const view = await open()
    expect(within(view).getByText('Ce protocole ne décrit aucun message : il ne contient que des types.')).toBeInTheDocument()
    const noeud = within(view).getByRole('article', { name: 'exemple.riche.Noeud' })
    const suivant = within(noeud).getByText('suivant').closest('tr')!
    expect(within(suivant).getByText('facultatif')).toBeInTheDocument()
    expect(within(suivant).getByRole('link', { name: 'exemple.riche.Noeud' })).toHaveAttribute('href', '#avro-type-exemple.riche.Noeud')

    const riche = within(view).getByRole('article', { name: 'Riche' })
    const valeur = within(riche).getByText('valeur').closest('tr')!
    // Une union de plusieurs types : `string | long | Inconnu`, le dernier non décrit.
    expect(within(valeur).getByText('| Inconnu')).toBeInTheDocument()
    expect(within(valeur).queryByRole('link', { name: /Inconnu/ })).toBeNull()
    expect(within(valeur).getByText('non décrit')).toBeInTheDocument()
    const montant = within(riche).getByText('montant').closest('tr')!
    expect(within(montant).getByText('decimal(10, 2)')).toBeInTheDocument()
    expect(within(montant).getByText('Nombre décimal de 10 chiffres, dont 2 après la virgule')).toBeInTheDocument()
    expect(within(riche).getByText('Nombre décimal de 6 chiffres, sans chiffre après la virgule')).toBeInTheDocument()
    expect(within(within(riche).getByText('etiquettes').closest('tr')!).getByText('array<string>')).toBeInTheDocument()

    expect(within(view).getByText('Taille : 16 octets')).toBeInTheDocument()
    expect(within(view).getByText('Nombre décimal de 12 chiffres, dont 3 après la virgule')).toBeInTheDocument()
  })

  it('version illisible : l’onglet lecture facile le dit, l’onglet texte montre le fichier', async () => {
    setup({ view: null, readable_error: '# : « protocol » attendu' })
    await userEvent.click(within(await screen.findByRole('region', { name: 'Versions' })).getByRole('button', { name: 'Afficher' }))
    const banner = await screen.findByRole('status')
    expect(within(banner).getByText(/Ce fichier ne se lit pas/)).toBeInTheDocument()
    expect(within(banner).getByText('Détail : # : « protocol » attendu')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Texte brut' }))
    expect(await screen.findByText(/"protocol": "ProtocoleElements"/)).toBeInTheDocument()
  })
})
