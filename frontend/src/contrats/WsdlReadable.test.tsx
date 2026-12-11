import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { WsdlView } from '../apiClient'
import { ContratPage } from './ContratPage'
import { en } from '../locales/en'
import { fr } from '../locales/fr'
import cases from './wsdlReadable.cases.json'
import groupCases from './wsdlGroups.cases.json'
import wsdl20Cases from './wsdl20.cases.json'

// Lecture facile d'un contrat WSDL sur la fiche (ticket docflow 48c488ed). Exemple abstrait et
// inventé : « Contrat SOAP de test ». Les vues sont celles que le serveur rend
// (`wsdlReadable.cases.json`, tenu à jour par `backend/tests/test_contrats_pdf_wsdl.py`).

const SOAP = cases.soap_1_0 as WsdlView
const RICHE = cases.riche as WsdlView
// Groupes réutilisables dépliés (ticket dd80c797), vue tenue à jour par
// `backend/tests/test_contracts_wsdl_groups.py`.
const GROUPES = groupCases.groupes as WsdlView
// WSDL 2.0 (ticket 9ea15661), vues tenues à jour par `backend/tests/test_contracts_wsdl20.py`.
const WSDL20 = wsdl20Cases.wsdl20 as WsdlView
const SPECIAUX = wsdl20Cases.speciaux as WsdlView
const HERITAGE = wsdl20Cases.heritage as WsdlView
const BASE = '/api/spaces/s1/branches/b1/contrats'
vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const SCHEMA = {
  key: 'evenement', name: 'Evenement', operation: 'CreerElement', format: 'json-schema', recognition: '',
  versions: [{ name: '1.0', file: 'schemas/evenement/1.0.json', url: '', fetched_at: '', available: true }],
  next_version: '1.1', problems: [], flows: [],
}
const DETAIL = {
  key: 'CTR-SOAP-TEST', name: 'Contrat SOAP de test', format: 'wsdl', path: 'contrats/tests.ctr-soap-test.contrat.yaml',
  versions_deposited: 1, versions_raw: 0, versions_signaled: 0, documents: 0, problems: [],
  operations: ['LireElement', 'CreerElement'], flows: [], flow_count: 0, tags: [], tag_vocabulary: [],
  versions: [{ name: '1.0', origin: 'deposited', file: 'versions/1.0.wsdl', source: '', path: '', available: true, problems: [] }],
  document_list: [], schemas: [SCHEMA], schema_formats: ['json-schema'],
}
const VERSION = `${BASE}/CTR-SOAP-TEST/versions/1.0`
const TEXT = '<wsdl:definitions name="ServiceElements">'

function setup(version: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      let body: unknown = DETAIL
      if (path === '/api/session') body = { authenticated: true, capabilities: ['contrats:read'] }
      else if (path === VERSION) body = { name: '1.0', format: 'wsdl', file: 'versions/1.0.wsdl', text: TEXT, readable: null, ...version }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-SOAP-TEST']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

async function open(): Promise<HTMLElement> {
  await userEvent.click(within(await screen.findByRole('region', { name: 'Versions' })).getAllByRole('row')[1])
  return screen.findByLabelText('Lecture facile du contrat WSDL')
}

describe('Lecture facile d’un contrat WSDL sur la fiche (ticket 48c488ed)', () => {
  it('montre le service et son adresse, les opérations, les types ; l’onglet texte reste', async () => {
    setup({ view: SOAP, readable_error: null })
    const view = await open()
    expect(screen.getByRole('tab', { name: 'Lecture facile' })).toHaveAttribute('aria-selected', 'true')
    expect(within(view).getByText('Ce contrat propose 2 opérations.')).toBeInTheDocument()

    const services = within(view).getByRole('region', { name: 'Les services' })
    expect(within(services).getByText('ServiceElements')).toBeInTheDocument()
    expect(within(services).getByText('https://soap.exemple.test/elements')).toBeInTheDocument()
    expect(within(services).queryByRole('link')).toBeNull()
    expect(within(services).getByText('SOAP 1.1')).toBeInTheDocument()

    const lire = within(view).getByRole('article', { name: 'LireElement' })
    expect(within(lire).getByText('Lit un élément par son identifiant.')).toBeInTheDocument()
    expect(within(lire).getByRole('link', { name: 'LireElementRequete' })).toHaveAttribute('href', '#wsdl-element-LireElementRequete')
    expect(within(lire).getByRole('link', { name: 'LireElementReponse' })).toBeInTheDocument()
    expect(within(lire).getByText('Les erreurs possibles')).toBeInTheDocument()
    expect(within(lire).getByRole('link', { name: 'ErreurElement' })).toBeInTheDocument()
    expect(within(lire).getByText('urn:exemple:LireElement')).toBeInTheDocument()
    const creer = within(view).getByRole('article', { name: 'CreerElement' })
    // Les schémas complémentaires de l'opération restent signalés sous elle.
    expect(within(creer).getByRole('button', { name: 'Voir le schéma complémentaire' })).toBeInTheDocument()

    const element = within(view).getByRole('article', { name: 'Element' })
    expect(within(within(element).getByText('identifiant').closest('tr')!).getByText('obligatoire')).toBeInTheDocument()
    expect(within(within(element).getByText('libelle').closest('tr')!).getByText('facultatif')).toBeInTheDocument()
    const statut = within(view).getByRole('article', { name: 'StatutElement' })
    expect(within(statut).getByText('ACTIF')).toBeInTheDocument()
    expect(within(statut).getByText('INACTIF')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('tab', { name: 'Texte brut' }))
    expect(screen.queryByLabelText('Lecture facile du contrat WSDL')).toBeNull()
    expect(await screen.findByText(/wsdl:definitions name="ServiceElements"/)).toBeInTheDocument()
  })

  it('un clic sur Element mène à sa description, dans la page', async () => {
    setup({ view: SOAP, readable_error: null })
    const view = await open()
    const answer = within(view).getByRole('article', { name: 'LireElement' })
    const link = within(answer).getByRole('link', { name: 'Element' })
    expect(link).toHaveAttribute('href', '#wsdl-type-Element')
    const target = within(view).getByRole('article', { name: 'Element' })
    expect(target).toHaveAttribute('id', 'wsdl-type-Element')
    await userEvent.click(link)
    expect(target).toHaveFocus()
  })

  it('la documentation du fichier est du texte : rien ne s’exécute ni ne se charge', async () => {
    setup({ view: SOAP, readable_error: null })
    const view = await open()
    expect(within(view).getByText(/Les éléments de test\. <script>alert\(1\)<\/script>/)).toBeInTheDocument()
    expect(view.querySelector('script, img')).toBeNull()
  })

  it('répété, structure anonyme, type qui se cite, type non décrit, imports non suivis', async () => {
    setup({ view: RICHE, readable_error: null })
    const view = await open()
    expect(within(view).getByText('Ce contrat ne décrit aucune opération : il ne contient que des types.')).toBeInTheDocument()
    const noeud = within(view).getByRole('article', { name: 'Noeud' })
    const enfants = within(noeud).getByText('enfants').closest('tr')!
    expect(within(enfants).getByText('répété')).toBeInTheDocument()
    expect(within(enfants).getByRole('link', { name: 'Noeud' })).toHaveAttribute('href', '#wsdl-type-Noeud')
    expect(within(noeud).getByText('adresse.rue')).toBeInTheDocument()
    const pays = within(noeud).getByText('adresse.pays').closest('tr')!
    expect(within(pays).getByText('Inconnu')).toBeInTheDocument()
    expect(within(pays).queryByRole('link', { name: 'Inconnu' })).toBeNull()
    expect(within(pays).getByText('non décrit')).toBeInTheDocument()
    expect(within(within(noeud).getByText('courriel').closest('tr')!).getByText('au choix')).toBeInTheDocument()
    expect(within(within(noeud).getByText('version').closest('tr')!).getByText('attribut')).toBeInTheDocument()

    const imports = within(view).getByRole('region', { name: 'Les fichiers importés' })
    expect(within(imports).getByText('types-communs.xsd')).toBeInTheDocument()
    expect(within(imports).getByText('https://exemple.test/commun.wsdl')).toBeInTheDocument()
    expect(within(imports).queryByRole('link')).toBeNull()
  })

  it('version illisible : l’onglet lecture facile le dit, l’onglet texte montre le fichier', async () => {
    setup({ view: null, readable_error: 'WSDL 2.0' })
    await userEvent.click(within(await screen.findByRole('region', { name: 'Versions' })).getAllByRole('row')[1])
    const banner = await screen.findByRole('status')
    expect(within(banner).getByText(/Ce fichier ne se lit pas/)).toBeInTheDocument()
    expect(within(banner).getByText('Détail : WSDL 2.0')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Texte brut' }))
    expect(await screen.findByText(/wsdl:definitions name="ServiceElements"/)).toBeInTheDocument()
  })
})

describe('Groupes réutilisables d’un contrat WSDL (ticket dd80c797)', () => {
  const row = (article: HTMLElement, name: string) => within(article).getByText(name).closest('tr')!

  it('les champs d’un groupe et d’un groupe d’attributs apparaissent dans le type, dans l’ordre du fichier', async () => {
    setup({ view: GROUPES, readable_error: null })
    const view = await open()
    const element = within(view).getByRole('article', { name: 'Element' })
    const names = within(element)
      .getAllByRole('row')
      .slice(1)
      .map((tr) => tr.querySelector('strong')?.textContent)
    expect(names).toEqual(['identifiant', 'libelle', 'statut', 'creePar', 'version'])
    expect(within(row(element, 'identifiant')).getByText('obligatoire')).toBeInTheDocument()
    expect(within(row(element, 'libelle')).getByText('facultatif')).toBeInTheDocument()
    expect(within(row(element, 'creePar')).getByText('obligatoire')).toBeInTheDocument()
    expect(within(row(element, 'creePar')).getByText('attribut')).toBeInTheDocument()
    expect(within(row(element, 'version')).getByText('facultatif')).toBeInTheDocument()

    const variante = within(view).getByRole('article', { name: 'Variante' })
    for (const name of ['identifiant', 'libelle', 'code']) {
      expect(within(row(variante, name)).getByText('au choix')).toBeInTheDocument()
    }
    const liste = within(view).getByRole('article', { name: 'Liste' })
    expect(within(row(liste, 'identifiant')).getByText('facultatif')).toBeInTheDocument()
    expect(within(row(liste, 'identifiant')).getByText('répété')).toBeInTheDocument()
  })

  it('un groupe absent du fichier est signalé à l’endroit du type, non décrit', async () => {
    setup({ view: GROUPES, readable_error: null })
    const view = await open()
    const lacune = within(view).getByRole('article', { name: 'Lacune' })
    const rows = within(lacune).getAllByText('champs du groupe').map((label) => label.closest('tr')!)
    expect(rows).toHaveLength(2)
    expect(within(rows[0]).getByText('GroupeAbsent')).toBeInTheDocument()
    expect(within(rows[0]).getByText('non décrit')).toBeInTheDocument()
    expect(within(rows[1]).getByText('AttributsAbsents')).toBeInTheDocument()
    expect(within(lacune).queryByRole('link', { name: 'GroupeAbsent' })).toBeNull()
  })
})

describe('Lecture facile d’un contrat WSDL 2.0 (ticket 9ea15661)', () => {
  it('même présentation qu’en 1.1, avec la version du WSDL et le motif d’échange de chaque opération', async () => {
    setup({ view: WSDL20, readable_error: null })
    const view = await open()
    expect(within(view).getByText('Ce contrat propose 3 opérations.')).toBeInTheDocument()
    expect(within(view).getByText('Ce contrat est écrit en WSDL 2.0.')).toBeInTheDocument()
    const services = within(view).getByRole('region', { name: 'Les services' })
    expect(within(services).getByText('https://soap.exemple.test/elements')).toBeInTheDocument()
    expect(within(services).getByText('SOAP 1.2')).toBeInTheDocument()

    const lire = within(view).getByRole('article', { name: 'LireElement' })
    expect(within(lire).getByText('On envoie une demande, le service répond.')).toBeInTheDocument()
    expect(within(lire).getByText('demande et réponse')).toBeInTheDocument()
    expect(within(lire).getByRole('link', { name: 'LireElementRequete' })).toHaveAttribute('href', '#wsdl-element-LireElementRequete')
    expect(within(lire).getByRole('link', { name: 'LireElementReponse' })).toBeInTheDocument()
    expect(within(lire).getByRole('link', { name: 'ErreurElement' })).toBeInTheDocument()
    expect(within(lire).getByText('urn:exemple:LireElement')).toBeInTheDocument()

    const notifier = within(view).getByRole('article', { name: 'NotifierElement' })
    expect(within(notifier).getByText('On envoie un message, le service ne répond pas.')).toBeInTheDocument()
    expect(within(notifier).getByText('Motif d’échange :')).toBeInTheDocument()
    expect(within(notifier).getByText('envoi sans réponse')).toBeInTheDocument()
    expect(within(notifier).getByText('Rien.')).toBeInTheDocument()

    const statut = within(view).getByRole('article', { name: 'StatutElement' })
    expect(within(statut).getByText('ACTIF')).toBeInTheDocument()
  })

  it('#any, #none et #other en mots simples ; une faute non déclarée reste nommée, non décrite', async () => {
    setup({ view: SPECIAUX, readable_error: null })
    const view = await open()
    const sonder = within(view).getByRole('article', { name: 'Sonder' })
    expect(within(sonder).getByText('N’importe quel contenu.')).toBeInTheDocument()
    expect(within(sonder).getByText('Rien.')).toBeInTheDocument()
    expect(within(sonder).getByText('FauteAbsente')).toBeInTheDocument()
    expect(within(sonder).getByText('non décrit')).toBeInTheDocument()
    expect(within(sonder).queryByText(/#any|#none/)).toBeNull()
    const deposer = within(view).getByRole('article', { name: 'Deposer' })
    expect(within(deposer).getByText('Un contenu décrit hors XSD.')).toBeInTheDocument()
    expect(within(deposer).getByText('envoi sans réponse, une erreur peut revenir')).toBeInTheDocument()
  })

  it('les opérations héritées d’une interface étendue apparaissent, comptées une fois', async () => {
    setup({ view: HERITAGE, readable_error: null })
    const view = await open()
    expect(within(view).getByText('Ce contrat propose 4 opérations.')).toBeInTheDocument()
    const lire = within(view).getAllByRole('article', { name: 'Lire' })
    expect(lire).toHaveLength(2)
    expect(within(lire[0]).queryByText(/Héritée/)).toBeNull()
    expect(within(lire[1]).getByText('Héritée de l’interface Base')).toBeInTheDocument()
    // Extension circulaire : chaque interface reçoit l'opération de l'autre, une fois.
    expect(within(view).getAllByRole('article', { name: 'Partir' })).toHaveLength(2)
    expect(within(view).getByText('Héritée de l’interface Aller')).toBeInTheDocument()
    expect(within(view).getByText('Héritée de l’interface Retour')).toBeInTheDocument()
    expect(within(view).getAllByText('Le service envoie un message, sans qu’on le demande.').length).toBeGreaterThan(0)
  })

  it('le message « WSDL 2.0 n’est pas pris en charge » et son conseil ont disparu des traductions', () => {
    for (const locale of [fr, en]) {
      const tr = locale.translation as Record<string, unknown> & {
        collectCause: Record<string, string>
        collectCauseHelp: Record<string, string>
      }
      expect(tr.contractsSearchUnsupportedWsdl).toBeUndefined()
      expect(tr.collectCause.wsdl20_unsupported).toBeUndefined()
      expect(tr.collectCauseHelp.wsdl20_unsupported).toBeUndefined()
    }
  })
})
