import { render, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { App } from '../App'
import { readRecents } from './globalSearch'

// Un élément ouvert par n'importe quel chemin entre dans les derniers éléments ouverts (Gael,
// 30/12/2026) : ici, chaque sorte de fiche ouverte par son adresse seule, sans la recherche.
// L'adresse retenue est celle que le serveur donne au même élément dans ses résultats
// (`mcp_surface/page_links.py`) : sinon il figurerait deux fois.

const LEA = 'lea@example.org'
const CAPS = [
  'spaces:read', 'cartographie:read', 'contrats:read', 'definitions:read', 'documentation:read', 'themes:read',
  'sources:read', 'referentiels:read', 'curation:read', 'governance:read',
]
const B = '/api/spaces/s1/branches/b1'
const DOCUMENT = {
  id: 'guides/prise-en-main', nature: 'local', title: 'Prise en main', directory: 'guides', state: null, path: 'documentation/guides/prise-en-main.md', problems: [],
}

/** Adresse ouverte → ce que sa fiche lit, et ce qui doit être retenu. */
const PAGES: [string, Record<string, unknown>, { documentType: string; name: string; context?: string; url?: string }][] = [
  ['/cartographie/objets/application/LIVRE',
    { [`${B}/cartographie/objets/application/LIVRE`]: { type: 'application', key: 'LIVRE', name: 'Livre', path: 'x', schema: {}, properties: {} },
      [`${B}/cartographie/types`]: { types: [{ slug: 'application', title: 'Application' }] } },
    { documentType: 'carto_objet', name: 'Livre', context: 'Application' }],
  ['/cartographie/types/application', { [`${B}/cartographie/types/application`]: { slug: 'application', title: 'Application', model: {} } },
    { documentType: 'carto_type', name: 'Application' }],
  ['/cartographie/modeles/boutique', { [`${B}/cartographie/modeles/boutique`]: { slug: 'boutique', name: 'Boutique', problems: [] } },
    { documentType: 'carto_modele', name: 'Boutique' }],
  ['/cartographie/sequences/PAIEMENT', { [`${B}/cartographie/sequences/PAIEMENT`]: { key: 'PAIEMENT', name: 'Paiement', problems: [], content: '', annex: null, description: '' } },
    { documentType: 'sequence', name: 'Paiement' }],
  ['/cartographie/processus/RETOUR', { [`${B}/cartographie/processus/RETOUR`]: { key: 'RETOUR', name: 'Retour', problems: [], description: '' } },
    { documentType: 'processus', name: 'Retour' }],
  ['/cartographie/decisions/REMISE', { [`${B}/cartographie/decisions/REMISE`]: { key: 'REMISE', name: 'Remise', problems: [], content: '', description: '' } },
    { documentType: 'decision', name: 'Remise' }],
  ['/contrats/COMMANDES', { [`${B}/contrats/COMMANDES`]: { key: 'COMMANDES', name: 'Commandes', domain: '', tags: [], tag_vocabulary: [], versions: [], document_list: [], operations: [], problems: [], flows: [], files: [] } },
    { documentType: 'contrat', name: 'Commandes' }],
  ['/definitions/panier', { [`${B}/definitions/panier`]: { key: 'panier', term: 'Panier', text: 'Un panier.', synonyms: [], synonym_cultures: {}, plurals_enabled: true, plurals: [], culture_names: [], problems: [], objects: [], datasets: [], fields: [] } },
    { documentType: 'definition', name: 'Panier' }],
  ['/themes/rentree', { [`${B}/themes/rentree`]: { slug: 'rentree', label: 'Rentrée', description: '', path: '', elements: [], documents: [], problems: [], state: null } },
    { documentType: 'theme', name: 'Rentrée' }],
  ['/sources/stock', { [`${B}/sources`]: { sources: [{ slug: 'stock', ok: true, label: 'Stock', type: 'git' }] } },
    { documentType: 'source', name: 'Stock' }],
  ['/referentiels/pays', { [`${B}/referentiels/pays`]: { name: 'pays', title: 'Pays', model: { type: 'object', 'x-key': ['code'], properties: { code: { type: 'string' } } }, model_yaml: '', model_path: '', count: 0, unpublished: false, readonly: false }, [`${B}/referentiels`]: { referentiels: [], readonly: false } },
    { documentType: 'referentiel_modele', name: 'Pays' }],
  ['/domaines/ventes', { [`${B}/domains/ventes`]: { name: 'ventes', label: 'Ventes', description: '', datasets: [], relationships: [], references: [], metrics: [], assets: [], warnings: [] } },
    { documentType: 'domaine', name: 'Ventes' }],
  ['/documentation?doc=guides%2Fprise-en-main', { [`${B}/documentation`]: { directories: [{ id: 'guides', parent: '', name: 'Guides' }], documents: [DOCUMENT], problems: [] } },
    { documentType: 'documentation', name: 'Prise en main' }],
  // Un document de contrat lu depuis la Documentation : son adresse reste celle du contrat.
  ['/documentation?doc=contrats%2Fguide',
    { [`${B}/documentation`]: { directories: [], documents: [{ ...DOCUMENT, id: 'contrats/guide', title: 'Guide', directory: '', contract: { key: 'COMMANDES', name: 'Commandes', document: 'guide' } }], problems: [] } },
    { documentType: 'contrat_document', name: 'Guide', context: 'Commandes', url: '/contrats/COMMANDES?document=guide' }],
]

const COMMON: Record<string, unknown> = {
  '/api/session': { bootstrap_required: false, authenticated: true, user: { email: LEA, role: 'user' }, capabilities: [], space_capabilities: CAPS, is_admin: false },
  '/api/me/bienvenue': { show: false, domain: null, spaces: [] },
  '/api/spaces': { spaces: [{ id: 's1', name: 'Librairie', slug: 'librairie', repo_url: '', my_rights: [] }] },
  '/api/spaces/s1/branches': { branches: [{ id: 'b1', label: 'Base', slug: 'base', kind: 'base', git_ref: 'main' }], viewed_branch_id: 'b1' },
  '/api/spaces/s1/me': { capabilities: CAPS },
}

const asked: string[] = []
function open(address: string, replies: Record<string, unknown>) {
  const all = { ...COMMON, ...replies }
  asked.length = 0
  vi.stubGlobal('fetch', vi.fn((input: string) => {
    const path = String(input).split('?')[0]
    asked.push(path)
    const body = all[path]
    return Promise.resolve({ ok: body !== undefined, status: body === undefined ? 404 : 200, text: () => Promise.resolve(JSON.stringify(body ?? { error: 'not_found' })) })
  }))
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[address]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(async () => {
  window.localStorage.clear()
  await i18n.changeLanguage('fr')
})
afterEach(() => vi.unstubAllGlobals())

it.each(PAGES)('%s', async (address, replies, expected) => {
  open(address, replies)
  await waitFor(() => expect(readRecents(LEA, 's1'), asked.join('\n')).toEqual([{ kind: 'document', url: address, ...expected }]), { timeout: 3000 })
})

it.each(PAGES.map(([address]) => address))('%s introuvable : rien n’est retenu', async (address) => {
  open(address, {})
  await waitFor(() => expect(asked.some((p) => p.startsWith(B))).toBe(true))
  await new Promise((r) => setTimeout(r, 50))
  expect(readRecents(LEA, 's1')).toEqual([])
})
