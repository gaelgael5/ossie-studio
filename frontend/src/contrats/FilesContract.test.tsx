import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ContratFilesColumn, ContratFilesSpec, ContratSpecification } from '../apiClient'
import { ContratPage } from './ContratPage'

// Fiche d'un contrat de fichiers (ticket c568a195). L'exemple est celui du ticket, abstrait
// et inventé : « Contrat de test », parties « Partie A » et « Partie B », FICHIER_A et
// FICHIER_B.

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

const BASE = '/api/spaces/s1/branches/b1/contrats/CTR-TEST'
const SPEC_URL = `${BASE}/versions/1.0`

function column(name: string, extra: Partial<ContratFilesColumn> = {}): ContratFilesColumn {
  return { name, type: 'texte', length: null, format: '', example: '', description: '', obligation: 'facultative', list_key: '', multiple: null, ...extra }
}

const SHAPE_B = { kind: 'separateur', separator: ',', encoding: 'utf-8', bom: true, header: true, quote: '"', escape: '"' }

const SPEC: ContratFilesSpec = {
  parties: [
    { key: 'partie-a', name: 'Partie A' },
    { key: 'partie-b', name: 'Partie B' },
  ],
  files: [
    {
      key: 'fichier-a',
      name: 'FICHIER_A',
      description: '',
      emitters: ['partie-a'],
      name_pattern: '',
      shape: { kind: 'separateur', separator: ';', encoding: 'utf-8', bom: false, header: false, quote: '', escape: '' },
      columns: [column('Identifiant'), column('Date', { type: 'date' }), column('Valeur', { type: 'decimal' })],
      controlled_by: '',
      rules: [],
    },
    {
      key: 'fichier-b',
      name: 'FICHIER_B',
      description: 'Les lignes échangées.',
      emitters: ['partie-a', 'partie-b'],
      name_pattern: 'FICHIER_B_<AAAAMMJJ>_<NNN>.csv',
      shape: SHAPE_B,
      columns: [
        column('Identifiant', { length: 40, obligation: 'obligatoire' }),
        column('TypeLigne', { obligation: 'obligatoire' }),
        column('Code', { list_key: 'codes' }),
        column('Horodatage', { type: 'date-heure', format: 'YYYY-MM-DDTHH:MM:SSZ' }),
        column('Attributs', {
          length: 255,
          multiple: {
            separator: '|',
            pair: '=',
            keys: [
              { key: 'CLE_A', type: 'texte', format: '', list_key: 'valeurs-a', description: 'Valeur fermée' },
              { key: 'CLE_B', type: 'decimal', format: '12.5', list_key: '', description: '' },
              { key: 'CLE_C', type: 'texte', format: '[A-Z]{2}[0-9]{4}', list_key: '', description: '' },
            ],
          },
        }),
        column('Commentaire', { description: 'Texte libre, entre guillemets s’il contient une virgule.' }),
      ],
      controlled_by: '',
      rules: [],
    },
  ],
  lists: [
    {
      key: 'codes',
      name: 'Codes',
      description: '',
      values: [
        { value: 'C1', description: 'Premier code' },
        { value: 'C2', description: 'Deuxième code' },
        { value: 'C3', description: 'Troisième code' },
      ],
    },
    { key: 'valeurs-a', name: 'Valeurs de CLE_A', description: '', values: [{ value: 'X', description: '' }, { value: 'Y', description: '' }] },
  ],
}

function specification(spec: ContratFilesSpec = SPEC): ContratSpecification {
  return {
    version: '1.0',
    frozen: false,
    note: '',
    updated_at: '2026-12-08T10:00:00Z',
    spec,
    problems: [],
    column_types: ['texte', 'entier', 'decimal', 'date', 'date-heure', 'booleen'],
    obligations: ['obligatoire', 'facultative', 'vide'],
    shapes: ['separateur'],
  }
}

// Versions d'un contrat de fichiers (ticket 7a284a06) : notes et dates inventées.
const NOTES: Record<string, string> = { '1.0': 'Première diffusion.', '1.1': 'Ajout de CLE_C.' }
const UPDATED: Record<string, string> = { '1.0': '2026-12-01T09:00:00Z', '1.1': '2026-12-08T10:00:00Z' }
const NEXT: Record<string, string> = { '1.0': '1.1', '1.1': '1.2' }

function detail(versions: string[]) {
  return {
    key: 'CTR-TEST',
    name: 'Contrat de test',
    format: 'fichiers',
    domain: 'tests',
    path: 'contrats/tests.ctr-test.contrat.yaml',
    versions_deposited: 0,
    versions_raw: 0,
    versions_written: versions.length,
    versions_signaled: 0,
    documents: 0,
    problems: [],
    state: null,
    tags: [],
    tag_vocabulary: [],
    operations: [],
    flows: [],
    document_list: [],
    next_version: versions.length ? NEXT[versions[versions.length - 1]] ?? '1.1' : 'v1',
    versions: versions.map((name) => ({
      name,
      origin: 'written',
      file: '',
      source: '',
      path: '',
      note: NOTES[name] ?? '',
      updated_at: UPDATED[name] ?? '',
      available: true,
      problems: [],
    })),
  }
}

type Call = { method: string; path: string; body: unknown }

function setup(options: { capabilities?: string[]; versions?: string[]; spec?: ContratFilesSpec; refuse?: { error: string; detail: string }; shareable?: boolean } = {}) {
  const calls: Call[] = []
  const capabilities = options.capabilities ?? ['contrats:read', 'contrats:write']
  // Le retrait de la dernière version la retire aussi des réponses suivantes.
  let versions = options.versions ?? ['1.0']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : undefined
      if (method !== 'GET') calls.push({ method, path, body })
      let answer: unknown = {}
      if (path === '/api/session') answer = { authenticated: true, capabilities }
      else if (path === `${BASE}/versions/v1/specification`) answer = { ...specification({ parties: [], files: [], lists: [] }), version: 'v1' }
      else if (path.startsWith(`${BASE}/versions/`) && path.endsWith('/specification')) {
        const name = decodeURIComponent(path.slice(`${BASE}/versions/`.length, -'/specification'.length))
        answer = { ...specification(options.spec), version: name, frozen: name !== versions[versions.length - 1], note: NOTES[name] ?? '' }
      }
      else if (method !== 'GET' && options.refuse) {
        const refused = { error: options.refuse.error, error_args: { detail: options.refuse.detail } }
        return Promise.resolve({ ok: false, status: 422, text: () => Promise.resolve(JSON.stringify(refused)) })
      } else if (method === 'DELETE' && path === `${BASE}/versions/${encodeURIComponent(versions[versions.length - 1])}`) {
        versions = versions.slice(0, -1)
        answer = detail(versions)
      }
      else if (path === `${BASE}/versions` && method === 'POST') answer = { ...detail(['v1']), specification: { ...specification({ parties: [], files: [], lists: [] }), version: 'v1' } }
      else if (method !== 'GET') answer = { ...detail(versions), specification: specification(options.spec) }
      else if (path === `${BASE}/diffusion`) answer = { published: true, can_share: false, link: null }
      else if (path === BASE) answer = { ...detail(versions), shareable: options.shareable }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(answer)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/contrats/CTR-TEST']}>
        <Routes>
          <Route path="/contrats/:key" element={<ContratPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
})

async function fileBlock(name: string): Promise<HTMLElement> {
  return screen.findByRole('article', { name })
}

describe('Fiche d’un contrat de fichiers (ticket c568a195)', () => {
  it('sans version : aucune zone de dépôt, « Créer la première version » avec le nom proposé', async () => {
    const calls = setup({ versions: [] })
    expect(await screen.findByText(/aucune version : créez la première/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Déposer une version' })).toBeNull()
    expect(screen.getByLabelText('Nom de la première version')).toHaveValue('v1')
    await userEvent.click(screen.getByRole('button', { name: 'Créer la première version' }))
    await waitFor(() => expect(calls).toContainEqual({ method: 'POST', path: `${BASE}/versions`, body: { name: 'v1' } }))
    expect(await screen.findByText('Aucun fichier décrit.')).toBeInTheDocument()
  })

  it('tout le contrat se lit : parties, forme, colonnes numérotées, catalogue de clés, listes', async () => {
    setup()
    const fileB = await fileBlock('FICHIER_B')
    expect(within(fileB).getByText('fichier-b')).toBeInTheDocument()
    expect(within(fileB).getByText('Partie A, Partie B')).toBeInTheDocument()
    expect(within(fileB).getByText('FICHIER_B_<AAAAMMJJ>_<NNN>.csv')).toBeInTheDocument()
    expect(
      within(fileB).getByText('séparateur « , » · utf-8 avec BOM · ligne d’en-tête · guillemets « " » · échappement par doublement'),
    ).toBeInTheDocument()
    const table = within(fileB).getByRole('table', { name: 'Colonnes de FICHIER_B' })
    const rows = within(table).getAllByRole('row').filter((r) => within(r).queryAllByRole('cell').length > 2)
    expect(rows.map((r) => within(r).getAllByRole('cell').slice(0, 2).map((c) => c.textContent))).toEqual([
      ['1', 'Identifiant'],
      ['2', 'TypeLigne'],
      ['3', 'Code'],
      ['4', 'Horodatage'],
      ['5', 'Attributs'],
      ['6', 'Commentaire'],
    ])
    expect(within(rows[0]).getByText('Obligatoire')).toBeInTheDocument()
    expect(within(rows[2]).getByText('Codes')).toBeInTheDocument()
    expect(within(rows[3]).getByText('Date et heure')).toBeInTheDocument()
    const keys = within(table).getByRole('list', { name: 'Clés de Attributs' })
    expect(keys).toHaveTextContent('CLE_A (Texte, Valeurs de CLE_A) — Valeur fermée')
    expect(keys).toHaveTextContent('CLE_B (Nombre décimal, 12.5)')
    expect(keys).toHaveTextContent('CLE_C (Texte, [A-Z]{2}[0-9]{4})')
    expect(within(table).getByText(/Liste séparée par « \| »/)).toBeInTheDocument()
    const codes = await screen.findByRole('article', { name: 'Codes' })
    expect(within(codes).getByText('Rattachée à : FICHIER_B · Code')).toBeInTheDocument()
    expect(within(codes).getByRole('table', { name: 'Valeurs de Codes' })).toHaveTextContent('C1Premier code')
    expect(screen.getByRole('region', { name: 'Parties' })).toHaveTextContent('partie-bPartie B')
  })

  it('ajouter un fichier : clé, parties émettrices, modèle de nom et forme', async () => {
    const calls = setup()
    await fileBlock('FICHIER_B')
    await userEvent.click(screen.getByRole('button', { name: '+ Ajouter un fichier' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouveau fichier' })
    await userEvent.type(within(dialog).getByLabelText(/Clé du fichier/), 'Fichier-C')
    await userEvent.type(within(dialog).getByLabelText('Nom du fichier'), 'FICHIER_C')
    await userEvent.click(within(dialog).getByLabelText('Partie B'))
    await userEvent.type(within(dialog).getByLabelText(/Modèle du nom/), 'FICHIER_C.csv')
    await userEvent.selectOptions(within(dialog).getByLabelText('Séparateur'), 'tabulation')
    await userEvent.click(within(dialog).getByLabelText('Ligne d’en-tête'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0]).toEqual({
      method: 'PUT',
      path: `${SPEC_URL}/fichiers/fichier-c`,
      body: {
        name: 'FICHIER_C',
        description: '',
        emitters: ['partie-b'],
        name_pattern: 'FICHIER_C.csv',
        shape: { kind: 'separateur', separator: '\t', encoding: 'utf-8', bom: false, header: true, quote: '', escape: '' },
        create: true,
      },
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('modifier un fichier garde sa clé ; sa forme est préremplie', async () => {
    const calls = setup()
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: 'Modifier le fichier' }))
    const dialog = screen.getByRole('dialog', { name: 'Fichier FICHIER_B' })
    expect(within(dialog).getByLabelText(/Clé du fichier/)).toBeDisabled()
    expect(within(dialog).getByLabelText('Séparateur')).toHaveValue(',')
    expect(within(dialog).getByLabelText(/Marque d’ordre des octets/)).toBeChecked()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0]).toMatchObject({ path: `${SPEC_URL}/fichiers/fichier-b`, body: { shape: SHAPE_B, create: false } })
  })

  it('ajouter une colonne qui contient des paires clé-valeur, avec son catalogue', async () => {
    const calls = setup()
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: '+ Ajouter une colonne' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle colonne de FICHIER_B' })
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'Options')
    await userEvent.type(within(dialog).getByLabelText('Longueur'), '80')
    await userEvent.click(within(dialog).getByLabelText('La colonne contient une liste'))
    await userEvent.click(within(dialog).getByLabelText('Paires clé-valeur'))
    await userEvent.click(within(dialog).getByRole('button', { name: '+ Ajouter une clé' }))
    await userEvent.type(within(dialog).getByLabelText('Clé 1'), 'CLE_A')
    await userEvent.selectOptions(within(dialog).getByLabelText('Liste de valeurs de la clé 1'), 'valeurs-a')
    await userEvent.click(within(dialog).getByRole('button', { name: '+ Ajouter une clé' }))
    await userEvent.type(within(dialog).getByLabelText('Clé 2'), 'CLE_B')
    await userEvent.selectOptions(within(dialog).getByLabelText('Type de la clé 2'), 'decimal')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0]).toEqual({
      method: 'PUT',
      path: `${SPEC_URL}/fichiers/fichier-b/colonnes`,
      body: {
        previous: '',
        column: {
          ...column('Options', { length: 80 }),
          multiple: {
            separator: '|',
            pair: '=',
            keys: [
              { key: 'CLE_A', type: 'texte', format: '', list_key: 'valeurs-a', description: '' },
              { key: 'CLE_B', type: 'decimal', format: '', list_key: '', description: '' },
            ],
          },
        },
      },
    })
  })

  it('rattacher une liste à une colonne existante (modification, nom actuel en `previous`)', async () => {
    const calls = setup()
    const fileA = await fileBlock('FICHIER_A')
    await userEvent.click(within(fileA).getByRole('button', { name: 'Modifier Identifiant' }))
    const dialog = screen.getByRole('dialog', { name: 'Colonne Identifiant' })
    await userEvent.selectOptions(within(dialog).getByLabelText('Liste de valeurs'), 'codes')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0]).toMatchObject({
      path: `${SPEC_URL}/fichiers/fichier-a/colonnes`,
      body: { previous: 'Identifiant', column: { name: 'Identifiant', list_key: 'codes' } },
    })
  })

  it('déplacer et retirer une colonne', async () => {
    const calls = setup()
    const fileB = await fileBlock('FICHIER_B')
    expect(within(fileB).getByRole('button', { name: 'Monter Identifiant' })).toBeDisabled()
    expect(within(fileB).getByRole('button', { name: 'Descendre Commentaire' })).toBeDisabled()
    await userEvent.click(within(fileB).getByRole('button', { name: 'Monter Attributs' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({ method: 'POST', path: `${SPEC_URL}/fichiers/fichier-b/colonnes/deplacer`, body: { column: 'Attributs', position: 3 } })
    await userEvent.click(within(fileB).getByRole('button', { name: 'Retirer Commentaire' }))
    await userEvent.click(within(fileB).getByRole('button', { name: 'Retirer' }))
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(calls[1]).toMatchObject({ method: 'DELETE', path: `${SPEC_URL}/fichiers/fichier-b/colonnes?colonne=Commentaire` })
  })

  it('créer une liste de valeurs, chaque valeur avec sa description', async () => {
    const calls = setup()
    await fileBlock('FICHIER_B')
    await userEvent.click(screen.getByRole('button', { name: '+ Ajouter une liste' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle liste de valeurs' })
    await userEvent.type(within(dialog).getByLabelText(/Clé de la liste/), 'etats')
    await userEvent.type(within(dialog).getByLabelText('Nom de la liste'), 'États')
    for (const [rank, value, description] of [
      [1, 'E1', 'Ouvert'],
      [2, 'E2', 'Fermé'],
    ] as const) {
      await userEvent.click(within(dialog).getByRole('button', { name: '+ Ajouter une valeur' }))
      await userEvent.type(within(dialog).getByLabelText(`Valeur ${rank}`), value)
      await userEvent.type(within(dialog).getByLabelText(`Description de la valeur ${rank}`), description)
    }
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({
      method: 'PUT',
      path: `${SPEC_URL}/listes/etats`,
      body: {
        name: 'États',
        description: '',
        values: [
          { value: 'E1', description: 'Ouvert' },
          { value: 'E2', description: 'Fermé' },
        ],
        create: true,
        renames: [],
      },
    })
  })

  it('ajouter une partie', async () => {
    const calls = setup()
    await fileBlock('FICHIER_B')
    await userEvent.click(screen.getByRole('button', { name: '+ Ajouter une partie' }))
    const form = screen.getByRole('form', { name: '+ Ajouter une partie' })
    await userEvent.type(within(form).getByLabelText('Clé de la partie'), 'partie-c')
    await userEvent.type(within(form).getByLabelText('Nom de la partie'), 'Partie C')
    await userEvent.click(within(form).getByRole('button', { name: 'Ajouter' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({ method: 'PUT', path: `${SPEC_URL}/parties/partie-c`, body: { name: 'Partie C', create: true } })
  })

  it('une erreur du serveur est montrée dans la fenêtre, qui reste ouverte', async () => {
    setup({ refuse: { error: 'contract_files_duplicate', detail: '1.0 · fichier-b · Code' } })
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: '+ Ajouter une colonne' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle colonne de FICHIER_B' })
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'Code')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(await within(dialog).findByText('« 1.0 · fichier-b · Code » apparaît deux fois.')).toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Nouvelle colonne de FICHIER_B' })).toBeInTheDocument()
  })

  it('sans « Contrats : modifier » : tout se lit, aucun bouton d’écriture', async () => {
    setup({ capabilities: ['contrats:read'] })
    const fileB = await fileBlock('FICHIER_B')
    expect(within(fileB).getByRole('table', { name: 'Colonnes de FICHIER_B' })).toBeInTheDocument()
    for (const name of ['+ Ajouter un fichier', '+ Ajouter une partie', '+ Ajouter une liste', 'Modifier le fichier', '+ Ajouter une colonne', 'Coller depuis un tableur', 'Importer depuis un schéma']) {
      expect(screen.queryByRole('button', { name })).toBeNull()
    }
    expect(screen.queryByRole('button', { name: /^Monter|^Modifier|^Retirer/ })).toBeNull()
    expect(screen.queryByRole('columnheader', { name: 'Actions' })).toBeNull()
  })

  it('coller des colonnes depuis un tableur : aperçu, puis un seul ajout de toutes', async () => {
    const calls = setup()
    const fileA = await fileBlock('FICHIER_A')
    await userEvent.click(within(fileA).getByRole('button', { name: 'Coller depuis un tableur' }))
    const dialog = screen.getByRole('dialog', { name: 'Coller des colonnes dans FICHIER_A' })
    await userEvent.click(within(dialog).getByLabelText('Lignes copiées depuis un tableur'))
    await userEvent.paste('Nom du champ\tType\tLongueur\tObligatoire\tLibellé\nCode\tTexte\t3\tO\tLe code\nMontant\tdécimal\t\tN\t"Montant, en euros"\n')
    expect(within(dialog).getByLabelText('La première ligne contient les titres')).toBeChecked()
    expect(within(dialog).getByLabelText('Contenu de la colonne collée 5 Libellé')).toHaveValue('description')
    const preview = within(dialog).getByRole('table', { name: 'Colonnes à ajouter' })
    // Numérotées à la suite des trois colonnes du fichier.
    expect(within(preview).getAllByRole('row').slice(1).map((r) => r.textContent)).toEqual([
      // Ce qui a été compris : le type et l'obligation par leur libellé.
      '4CodeTexte3ObligatoireLe code',
      '5MontantNombre décimalFacultativeMontant, en euros',
    ])
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter 2 colonnes' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({
      method: 'POST',
      path: `${SPEC_URL}/fichiers/fichier-a/colonnes/ajouter`,
      body: {
        columns: [
          column('Code', { length: 3, obligation: 'obligatoire', description: 'Le code' }),
          column('Montant', { type: 'decimal', description: 'Montant, en euros' }),
        ],
      },
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('coller : une valeur non reconnue bloque l’ajout et dit quoi corriger', async () => {
    const calls = setup()
    const fileA = await fileBlock('FICHIER_A')
    await userEvent.click(within(fileA).getByRole('button', { name: 'Coller depuis un tableur' }))
    const dialog = screen.getByRole('dialog', { name: 'Coller des colonnes dans FICHIER_A' })
    await userEvent.click(within(dialog).getByLabelText('Lignes copiées depuis un tableur'))
    await userEvent.paste('Identifiant\tTexte\nCode\tNumérique')
    expect(within(dialog).getByLabelText('La première ligne contient les titres')).not.toBeChecked()
    const problems = within(dialog).getByRole('list', { name: 'À corriger avant d’ajouter' })
    expect(problems).toHaveTextContent('Colonne 4 (Identifiant) : le nom « Identifiant » est déjà une colonne du fichier.')
    expect(problems).toHaveTextContent('Colonne 5 (Code) : type « Numérique » non reconnu')
    expect(within(dialog).getByRole('button', { name: 'Ajouter 2 colonnes' })).toBeDisabled()
    // Ignorer la colonne des types lève ce problème ; le nom pris reste à corriger.
    await userEvent.selectOptions(within(dialog).getByLabelText('Contenu de la colonne collée 2'), 'ignore')
    expect(problems).not.toHaveTextContent('Numérique')
    expect(within(dialog).getByRole('button', { name: 'Ajouter 2 colonnes' })).toBeDisabled()
    expect(calls).toHaveLength(0)
  })

  // Importer depuis un schéma (Gael, 14/12/2026) : collé, ou chargé depuis un fichier.
  const SCHEMA = `properties:
  Client:
    $ref: client.schema.yaml
  Commentaire:
    type: string
  Etat:
    enum:
    - neuf
    - occasion
    type: string
  Identifiant:
    type: string
  Prix:
    type: number
  Quantite:
    type: integer
  Reference:
    description: Référence de l'article.
    maxLength: 20
    type: string
required:
- Reference
type: object
`

  it('importer depuis un schéma collé : aperçu, case décochée, un seul ajout', async () => {
    const calls = setup()
    const fileA = await fileBlock('FICHIER_A')
    await userEvent.click(within(fileA).getByRole('button', { name: 'Importer depuis un schéma' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer des colonnes dans FICHIER_A depuis un schéma' })
    await userEvent.click(within(dialog).getByLabelText('Schéma JSON ou YAML'))
    await userEvent.paste(SCHEMA)
    const preview = within(dialog).getByRole('table', { name: 'Colonnes à ajouter' })
    // Numérotées à la suite des trois colonnes du fichier ; le type et l'obligation par leur libellé.
    // Les valeurs permises d'Etat deviennent une liste nouvelle, rattachée à la colonne.
    expect(within(preview).getAllByRole('row').slice(1).map((r) => r.textContent)).toEqual([
      '4CommentaireTexteFacultative',
      '5EtatTexteFacultativenouvelle liste etat : neuf, occasion',
      '6PrixNombre décimalFacultative',
      '7QuantiteEntierFacultative',
      "8ReferenceTexte20ObligatoireRéférence de l'article.",
    ])
    const skipped = within(dialog).getByRole('list', { name: 'Propriétés non importées' })
    expect(skipped).toHaveTextContent('Client : renvoie à un autre objet (client.schema.yaml)')
    expect(skipped).toHaveTextContent('Identifiant : déjà une colonne du fichier.')
    await userEvent.click(within(dialog).getByLabelText('Ajouter la colonne Commentaire'))
    expect(within(preview).getAllByRole('row')[1]).toHaveTextContent('—Commentaire')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter 4 colonnes' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    // Une seule écriture : la liste nouvelle et les colonnes qui la citent.
    expect(calls[0]).toEqual({
      method: 'POST',
      path: `${SPEC_URL}/fichiers/fichier-a/colonnes/ajouter`,
      body: {
        columns: [
          column('Etat', { list_key: 'etat' }),
          column('Prix', { type: 'decimal' }),
          column('Quantite', { type: 'entier' }),
          column('Reference', { length: 20, obligation: 'obligatoire', description: "Référence de l'article." }),
        ],
        lists: [{ key: 'etat', name: 'Etat', description: '', values: [{ value: 'neuf', description: '' }, { value: 'occasion', description: '' }] }],
      },
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('importer depuis un schéma : une colonne décochée n’emporte pas sa liste', async () => {
    const calls = setup()
    const fileA = await fileBlock('FICHIER_A')
    await userEvent.click(within(fileA).getByRole('button', { name: 'Importer depuis un schéma' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer des colonnes dans FICHIER_A depuis un schéma' })
    await userEvent.click(within(dialog).getByLabelText('Schéma JSON ou YAML'))
    await userEvent.paste(SCHEMA)
    for (const name of ['Commentaire', 'Etat', 'Quantite', 'Reference']) await userEvent.click(within(dialog).getByLabelText(`Ajouter la colonne ${name}`))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Ajouter 1 colonne' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0].body).toEqual({ columns: [column('Prix', { type: 'decimal' })] })
  })

  it('importer depuis un fichier de schéma ; un texte illisible le dit, sans ajout possible', async () => {
    const calls = setup()
    const fileA = await fileBlock('FICHIER_A')
    await userEvent.click(within(fileA).getByRole('button', { name: 'Importer depuis un schéma' }))
    const dialog = screen.getByRole('dialog', { name: 'Importer des colonnes dans FICHIER_A depuis un schéma' })
    const json = JSON.stringify({ type: 'object', properties: { Code: { type: 'string' } } })
    await userEvent.upload(within(dialog).getByLabelText('Charger un fichier (.json, .yaml ou .yml)'), new File([json], 'article.schema.json', { type: 'application/json' }))
    expect(await within(dialog).findByText('Fichier chargé : article.schema.json')).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Schéma JSON ou YAML')).toHaveValue(json)
    expect(within(dialog).getByRole('button', { name: 'Ajouter 1 colonne' })).toBeEnabled()
    await userEvent.clear(within(dialog).getByLabelText('Schéma JSON ou YAML'))
    await userEvent.paste('properties: [a')
    expect(within(dialog).getByText(/^Texte illisible, ni JSON ni YAML/)).toBeInTheDocument()
    expect(within(dialog).queryByText('Fichier chargé : article.schema.json')).toBeNull()
    expect(within(dialog).getByRole('button', { name: 'Ajouter 0 colonne' })).toBeDisabled()
    expect(calls).toHaveLength(0)
  })

  it('plusieurs dizaines de colonnes : une recherche retrouve une colonne', async () => {
    const many = Array.from({ length: 40 }, (_, i) => column(`Colonne_${String(i + 1).padStart(2, '0')}`))
    const spec = { ...SPEC, files: [{ ...SPEC.files[1], columns: many }] }
    setup({ spec })
    const fileB = await fileBlock('FICHIER_B')
    expect(within(fileB).getByText('40 colonnes')).toBeInTheDocument()
    await userEvent.type(within(fileB).getByRole('searchbox', { name: 'Chercher une colonne' }), '_37')
    const table = within(fileB).getByRole('table', { name: 'Colonnes de FICHIER_B' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(1)
    expect(rows[0]).toHaveTextContent('37Colonne_37')
    // Filtré, l'ordre ne se change pas.
    expect(within(rows[0]).getByRole('button', { name: 'Monter Colonne_37' })).toBeDisabled()
  })
})

// --- Colonne qui commande et règles par valeur (ticket ec7c80e2) ---------------------------

const TYPES = ['TYPE_1', 'TYPE_2', 'TYPE_3', 'TYPE_4']

function rulesSpec(withRules: boolean, controlled = withRules, types = TYPES): ContratFilesSpec {
  const fileB = SPEC.files[1]
  return {
    ...SPEC,
    files: [
      SPEC.files[0],
      {
        ...fileB,
        columns: fileB.columns.map((c) => (c.name === 'TypeLigne' ? { ...c, list_key: 'type-ligne' } : c)),
        controlled_by: controlled ? 'TypeLigne' : '',
        rules: withRules
          ? [
              {
                value: 'TYPE_2',
                emitter: 'partie-a',
                description: 'Ligne d’ouverture',
                cells: [
                  { column: 'Code', obligation: 'vide', values: [], keys: [], note: '' },
                  { column: 'Attributs', obligation: 'facultative', values: [], keys: ['CLE_A', 'CLE_B'], note: '' },
                ],
              },
              {
                value: 'TYPE_4',
                emitter: 'partie-b',
                description: '',
                cells: [
                  { column: 'Code', obligation: 'obligatoire', values: ['C1', 'C2'], keys: [], note: 'C3 réservé' },
                  { column: 'Attributs', obligation: 'vide', values: [], keys: [], note: '' },
                ],
              },
            ]
          : [],
      },
    ],
    lists: [...SPEC.lists, { key: 'type-ligne', name: 'Type de ligne', description: '', values: types.map((value) => ({ value, description: '' })) }],
  }
}

describe('Règles par valeur (ticket ec7c80e2)', () => {
  it('la grille : une ligne par valeur, une case réglée se distingue d’une case par défaut', async () => {
    setup({ spec: rulesSpec(true) })
    const fileB = await fileBlock('FICHIER_B')
    const grid = within(fileB).getByRole('table', { name: 'Règles de FICHIER_B par valeur de TypeLigne' })
    const rows = within(grid).getAllByRole('row').slice(1)
    expect(rows.map((r) => within(r).getByRole('rowheader').textContent)).toEqual([
      'TYPE_1émetteur non dit',
      'TYPE_2Partie ALigne d’ouverture',
      'TYPE_3émetteur non dit',
      'TYPE_4Partie B',
    ])
    // La colonne qui commande n'est pas une colonne de la grille.
    expect(within(grid).queryByRole('columnheader', { name: /TypeLigne par défaut/ })).toBeNull()
    const code = (row: HTMLElement) => within(row).getAllByRole('cell')[1]
    expect(code(rows[0]).querySelector('.rule-mark')).toHaveClass('is-default')
    expect(code(rows[1]).querySelector('.rule-mark')).toHaveClass('is-vide')
    expect(code(rows[3])).toHaveTextContent('Oblig.C1, C2')
    expect(code(rows[3])).toHaveAttribute('title', expect.stringContaining('C3 réservé'))
  })

  it('la lecture par valeur montre toutes les colonnes, obligation et valeurs permises', async () => {
    setup({ spec: rulesSpec(true) })
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('tab', { name: 'Lecture par valeur' }))
    await userEvent.selectOptions(within(fileB).getByLabelText('Valeur de TypeLigne'), 'TYPE_4')
    expect(within(fileB).getByText('Émise par Partie B')).toBeInTheDocument()
    const table = within(fileB).getByRole('table', { name: 'Colonnes pour la valeur TYPE_4' })
    expect(within(table).getAllByRole('row').slice(1).map((r) => r.textContent)).toEqual([
      '1IdentifiantObligatoire (par défaut)——',
      '2TypeLigneObligatoire (par défaut)TYPE_4—',
      '3CodeObligatoireC1, C2—C3 réservé',
      '4HorodatageFacultative (par défaut)——',
      '5AttributsDoit rester vide——',
      '6CommentaireFacultative (par défaut)——',
    ])
  })

  it('choisir la colonne qui commande ; la retirer quand il y a des règles demande confirmation', async () => {
    const calls = setup({ spec: rulesSpec(false) })
    let fileB = await fileBlock('FICHIER_B')
    expect(within(fileB).getByText(/Aucune colonne qui commande \(facultatif\)/)).toBeInTheDocument()
    await userEvent.selectOptions(within(fileB).getByLabelText('Colonne qui commande'), 'TypeLigne')
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({ method: 'PUT', path: `${SPEC_URL}/fichiers/fichier-b/commande`, body: { column: 'TypeLigne' } })
    vi.unstubAllGlobals()
    cleanup()
    const again = setup({ spec: rulesSpec(true) })
    fileB = await fileBlock('FICHIER_B')
    await userEvent.selectOptions(within(fileB).getByLabelText('Colonne qui commande'), '')
    expect(within(fileB).getByRole('alert')).toHaveTextContent('Retirer la colonne qui commande supprime les règles de 2 valeurs.')
    expect(again).toHaveLength(0)
    await userEvent.click(within(fileB).getByRole('button', { name: 'Confirmer' }))
    await waitFor(() => expect(again).toHaveLength(1))
    expect(again[0]).toEqual({ method: 'PUT', path: `${SPEC_URL}/fichiers/fichier-b/commande`, body: { column: '' } })
  })

  it('sans « Contrats : modifier » : la grille et la lecture se consultent, sans choix possible', async () => {
    setup({ spec: rulesSpec(true), capabilities: ['contrats:read'] })
    const fileB = await fileBlock('FICHIER_B')
    expect(within(fileB).queryByLabelText('Colonne qui commande')).toBeNull()
    expect(within(fileB).getByText('TypeLigne', { selector: 'strong' })).toBeInTheDocument()
    expect(within(fileB).getByRole('table', { name: 'Règles de FICHIER_B par valeur de TypeLigne' })).toBeInTheDocument()
    expect(within(fileB).queryByRole('button', { name: /^Régler/ })).toBeNull()
  })

  it('régler TYPE_2 : Partie A, Code vide, Attributs facultative avec CLE_A et CLE_B', async () => {
    const calls = setup({ spec: rulesSpec(false, true) })
    const fileB = await fileBlock('FICHIER_B')
    const RULE = `${SPEC_URL}/fichiers/fichier-b/regles`
    await userEvent.click(within(fileB).getByRole('button', { name: 'Régler la valeur TYPE_2' }))
    let dialog = screen.getByRole('dialog', { name: 'TypeLigne = TYPE_2' })
    await userEvent.selectOptions(within(dialog).getByLabelText('Émise par'), 'Partie A')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({ method: 'PUT', path: RULE, body: { value: 'TYPE_2', emitter: 'partie-a', description: '', cells: [] } })

    await userEvent.click(await within(fileB).findByRole('button', { name: 'Régler Code pour TYPE_2' }))
    dialog = screen.getByRole('dialog', { name: 'Code quand TypeLigne = TYPE_2' })
    expect(within(dialog).getByRole('radio', { name: 'Par défaut (facultative)' })).toBeChecked()
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Doit rester vide' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(calls[1].body).toEqual({ value: 'TYPE_2', emitter: '', description: '', cells: [{ column: 'Code', obligation: 'vide', values: [], keys: [], note: '' }] })

    await userEvent.click(await within(fileB).findByRole('button', { name: 'Régler Attributs pour TYPE_2' }))
    dialog = screen.getByRole('dialog', { name: 'Attributs quand TypeLigne = TYPE_2' })
    // Les clés du catalogue de la colonne, et elles seules.
    expect(within(dialog).getAllByRole('checkbox').map((c) => c.closest('label')?.textContent)).toEqual(['CLE_A', 'CLE_B', 'CLE_C'])
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Facultative' }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'CLE_B' }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'CLE_A' }))
    await userEvent.type(within(dialog).getByLabelText('Note'), 'Commentaire libre')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls).toHaveLength(3))
    expect(calls[2].body).toEqual({
      value: 'TYPE_2',
      emitter: '',
      description: '',
      cells: [{ column: 'Attributs', obligation: 'facultative', values: [], keys: ['CLE_A', 'CLE_B'], note: 'Commentaire libre' }],
    })
  })

  it('TYPE_4 : Code obligatoire parmi C1 et C2 ; seules les valeurs de la liste se cochent, une fois', async () => {
    const calls = setup({ spec: rulesSpec(true) })
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: 'Régler Code pour TYPE_4' }))
    const dialog = screen.getByRole('dialog', { name: 'Code quand TypeLigne = TYPE_4' })
    expect(within(dialog).getByRole('radio', { name: 'Obligatoire' })).toBeChecked()
    const boxes = within(dialog).getAllByRole('checkbox')
    expect(boxes.map((c) => c.closest('label')?.textContent)).toEqual(['C1', 'C2', 'C3'])
    expect(boxes.map((c) => (c as HTMLInputElement).checked)).toEqual([true, true, false])
    expect(within(dialog).getByLabelText('Note')).toHaveValue('C3 réservé')
    // Doit rester vide : rien à permettre.
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Doit rester vide' }))
    expect(within(dialog).getByRole('checkbox', { name: 'C1' })).toBeDisabled()
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Obligatoire' }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'C2' }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'C3' }))
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'C2' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    // La règle entière est réécrite : les autres cases restent, l'ordre est celui de la liste.
    expect(calls[0]).toEqual({
      method: 'PUT',
      path: `${SPEC_URL}/fichiers/fichier-b/regles`,
      body: {
        value: 'TYPE_4',
        emitter: 'partie-b',
        description: '',
        cells: [
          { column: 'Code', obligation: 'obligatoire', values: ['C1', 'C2', 'C3'], keys: [], note: 'C3 réservé' },
          { column: 'Attributs', obligation: 'vide', values: [], keys: [], note: '' },
        ],
      },
    })
  })

  it('copier TYPE_2 vers TYPE_3 ; effacer les règles de TYPE_4 après confirmation', async () => {
    const calls = setup({ spec: rulesSpec(true) })
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: 'Régler la valeur TYPE_2' }))
    let dialog = screen.getByRole('dialog', { name: 'TypeLigne = TYPE_2' })
    const copy = within(dialog).getByRole('button', { name: 'Copier vers 0 valeur' })
    expect(copy).toBeDisabled()
    expect(within(dialog).queryByRole('checkbox', { name: 'TYPE_2' })).toBeNull()
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'TYPE_3' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Copier vers 1 valeur' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({ method: 'POST', path: `${SPEC_URL}/fichiers/fichier-b/regles/copier`, body: { source: 'TYPE_2', targets: ['TYPE_3'] } })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    await userEvent.click(within(fileB).getByRole('button', { name: 'Régler la valeur TYPE_4' }))
    dialog = screen.getByRole('dialog', { name: 'TypeLigne = TYPE_4' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Effacer les règles' }))
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Les règles de TYPE_4 seront effacées')
    expect(calls).toHaveLength(1)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirmer' }))
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(calls[1]).toEqual({ method: 'DELETE', path: `${SPEC_URL}/fichiers/fichier-b/regles?valeur=TYPE_4`, body: undefined })
  })

  it('une valeur ajoutée à la liste a toutes ses cases par défaut', async () => {
    setup({ spec: rulesSpec(true, true, [...TYPES, 'TYPE_5']) })
    const fileB = await fileBlock('FICHIER_B')
    const grid = within(fileB).getByRole('table', { name: 'Règles de FICHIER_B par valeur de TypeLigne' })
    const last = within(grid).getAllByRole('row').at(-1) as HTMLElement
    expect(within(last).getByRole('rowheader')).toHaveTextContent('TYPE_5émetteur non dit')
    const marks = within(last).getAllByRole('cell').map((c) => c.querySelector('.rule-mark'))
    expect(marks).toHaveLength(5)
    for (const mark of marks) expect(mark).toHaveClass('is-default')
  })

  it('retirer d’une liste une valeur qui sert dans les règles demande confirmation', async () => {
    const calls = setup({ spec: rulesSpec(true) })
    await fileBlock('FICHIER_B')
    await userEvent.click(screen.getByRole('button', { name: 'Modifier la liste Type de ligne' }))
    let dialog = screen.getByRole('dialog', { name: 'Liste Type de ligne' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retirer la valeur TYPE_2' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Enregistrer supprime aussi :FICHIER_B · TYPE_2 : ses règles')
    expect(calls).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer et enregistrer' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({
      method: 'PUT',
      path: `${SPEC_URL}/listes/type-ligne`,
      body: {
        name: 'Type de ligne',
        description: '',
        values: ['TYPE_1', 'TYPE_3', 'TYPE_4'].map((value) => ({ value, description: '' })),
        create: false,
        renames: [],
      },
    })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())

    // Une valeur permise d'une case est dite aussi ; une valeur sans règle s'enregistre sans question.
    await userEvent.click(screen.getByRole('button', { name: 'Modifier la liste Codes' }))
    dialog = screen.getByRole('dialog', { name: 'Liste Codes' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retirer la valeur C1' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    expect(within(dialog).getByRole('alert')).toHaveTextContent('FICHIER_B · TYPE_4 · Code : la valeur permise C1')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    // La valeur retirée est une saisie en cours : la fenêtre de la garde le demande (ticket 2 de
    // l'epic « Ne jamais perdre une saisie ») ; la perte se confirme dans la liste, pas ici.
    expect(screen.queryByRole('button', { name: 'Enregistrer et quitter' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    await userEvent.click(screen.getByRole('button', { name: 'Modifier la liste Codes' }))
    dialog = screen.getByRole('dialog', { name: 'Liste Codes' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Retirer la valeur C3' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls).toHaveLength(2))
  })
  it('renommer une valeur garde ses règles : aucune confirmation, le renommage est envoyé', async () => {
    const calls = setup({ spec: rulesSpec(true) })
    await fileBlock('FICHIER_B')
    await userEvent.click(screen.getByRole('button', { name: 'Modifier la liste Type de ligne' }))
    const dialog = screen.getByRole('dialog', { name: 'Liste Type de ligne' })
    const second = within(dialog).getByLabelText('Valeur 2')
    await userEvent.clear(second)
    await userEvent.type(second, 'TYPE_20')
    await userEvent.click(within(dialog).getByRole('button', { name: '+ Ajouter une valeur' }))
    await userEvent.type(within(dialog).getByLabelText('Valeur 5'), 'TYPE_5')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(within(dialog).queryByRole('alert')).toBeNull()
    expect(calls[0].body).toEqual({
      name: 'Type de ligne',
      description: '',
      values: ['TYPE_1', 'TYPE_20', 'TYPE_3', 'TYPE_4', 'TYPE_5'].map((value) => ({ value, description: '' })),
      create: false,
      // Une ligne ajoutée est une nouvelle valeur, jamais un renommage.
      renames: [{ old: 'TYPE_2', new: 'TYPE_20' }],
    })
  })
})

// --- Versions d'un contrat de fichiers (ticket 7a284a06) -------------------------------------

describe('Versions d’un contrat de fichiers (ticket 7a284a06)', () => {
  it('la dernière version est affichée et modifiable ; une ancienne est figée, en lecture seule', async () => {
    setup({ versions: ['1.0', '1.1'] })
    const panel = await screen.findByRole('region', { name: 'Versions' })
    const rows = within(within(panel).getByRole('table', { name: 'Versions du contrat' })).getAllByRole('row').slice(1)
    expect(rows.map((r) => within(r).getAllByRole('cell').slice(0, 2).map((c) => c.textContent))).toEqual([
      ['1.1 dernière', 'Ajout de CLE_C.'],
      ['1.0 figée', 'Première diffusion.'],
    ])
    expect(rows[0]).toHaveTextContent('affichée')
    expect(rows[0]).toHaveTextContent(/08\/12\/2026/)
    expect(await screen.findByRole('button', { name: '+ Ajouter un fichier' })).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'Afficher la version 1.0' }))
    expect(await within(panel).findByRole('note')).toHaveTextContent('Version 1.0 figée : lecture seule. Seule la dernière version (1.1) se modifie.')
    await screen.findByRole('article', { name: 'FICHIER_B' })
    expect(screen.queryByRole('button', { name: '+ Ajouter un fichier' })).toBeNull()
    expect(screen.queryByRole('button', { name: '+ Ajouter une partie' })).toBeNull()
    // La note se modifie sur la dernière version seulement.
    expect(within(panel).getAllByRole('button', { name: 'Modifier la note' })).toHaveLength(1)
    expect(within(rows[0]).getByRole('button', { name: 'Modifier la note' })).toBeInTheDocument()
  })

  it('nouvelle version : la suite de la dernière est proposée, la copie est demandée au serveur', async () => {
    const calls = setup({ versions: ['1.0', '1.1'] })
    const panel = await screen.findByRole('region', { name: 'Versions' })
    await userEvent.click(within(panel).getByRole('button', { name: 'Nouvelle version' }))
    expect(within(panel).getByLabelText('Nom de la nouvelle version')).toHaveValue('1.2')
    expect(within(panel).getByText(/copie complète de 1\.1/)).toBeInTheDocument()
    await userEvent.click(within(panel).getByRole('button', { name: 'Créer la version' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({ method: 'POST', path: `${BASE}/versions`, body: { name: '1.2' } })
  })

  it('un nom de version refusé : le message du serveur, rien n’est créé', async () => {
    setup({ versions: ['1.0', '1.1'], refuse: { error: 'contract_version_taken', detail: '1.1' } })
    const panel = await screen.findByRole('region', { name: 'Versions' })
    await userEvent.click(within(panel).getByRole('button', { name: 'Nouvelle version' }))
    const name = within(panel).getByLabelText('Nom de la nouvelle version')
    await userEvent.clear(name)
    await userEvent.type(name, '1.1')
    await userEvent.click(within(panel).getByRole('button', { name: 'Créer la version' }))
    expect(await within(panel).findByRole('alert')).toBeInTheDocument()
    expect(within(panel).getByLabelText('Nom de la nouvelle version')).toBeInTheDocument()
  })

  it('la note de la dernière version se saisit', async () => {
    const calls = setup({ versions: ['1.0', '1.1'] })
    const panel = await screen.findByRole('region', { name: 'Versions' })
    await userEvent.click(within(panel).getByRole('button', { name: 'Modifier la note' }))
    const dialog = screen.getByRole('dialog', { name: 'Note de la version 1.1' })
    const note = within(dialog).getByLabelText(/Note de version/)
    expect(note).toHaveValue('Ajout de CLE_C.')
    await userEvent.type(note, ' Correction du format de CLE_B.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(calls[0]).toEqual({ method: 'PUT', path: `${BASE}/versions/1.1/note`, body: { note: 'Ajout de CLE_C. Correction du format de CLE_B.' } })
  })

  it('sans « Contrats : modifier » : les versions se consultent, sans écriture', async () => {
    setup({ versions: ['1.0', '1.1'], capabilities: ['contrats:read'] })
    const panel = await screen.findByRole('region', { name: 'Versions' })
    expect(within(panel).queryByRole('button', { name: 'Nouvelle version' })).toBeNull()
    expect(within(panel).queryByRole('button', { name: 'Modifier la note' })).toBeNull()
    expect(within(panel).queryByRole('button', { name: /^Retirer/ })).toBeNull()
    expect(within(panel).getByRole('button', { name: 'Afficher la version 1.0' })).toBeInTheDocument()
    // Ticket 93a2df79 : qui lit le contrat télécharge le PDF de chaque version.
    for (const name of ['1.0', '1.1']) {
      const link = within(panel).getByRole('link', { name: `Télécharger le PDF de la version ${name}` })
      expect(link).toHaveAttribute('href', `${BASE}/versions/${name}/pdf`)
      expect(link).toHaveAttribute('download')
    }
  })

  it('retirer la dernière version après confirmation : l’avant-dernière redevient la dernière, modifiable', async () => {
    const calls = setup({ versions: ['1.0', '1.1'] })
    const panel = await screen.findByRole('region', { name: 'Versions' })
    // Seule la dernière se retire.
    expect(within(panel).getAllByRole('button', { name: /^Retirer la version/ })).toHaveLength(1)
    await userEvent.click(within(panel).getByRole('button', { name: 'Retirer la version 1.1' }))
    const dialog = screen.getByRole('dialog', { name: 'Retirer la version 1.1 ?' })
    expect(within(dialog).getByRole('alert')).toHaveTextContent('La version 1.0 redeviendra la dernière : elle sera de nouveau modifiable')
    // Annuler ne retire rien.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(calls).toHaveLength(0)
    await userEvent.click(within(panel).getByRole('button', { name: 'Retirer la version 1.1' }))
    await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Retirer la version' }))
    await waitFor(() => expect(calls).toEqual([{ method: 'DELETE', path: `${BASE}/versions/1.1`, body: undefined }]))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    const rows = within(within(panel).getByRole('table', { name: 'Versions du contrat' })).getAllByRole('row').slice(1)
    expect(rows.map((r) => within(r).getAllByRole('cell')[0].textContent)).toEqual(['1.0 dernière'])
    expect(within(panel).queryByRole('note')).toBeNull()
    expect(await screen.findByRole('button', { name: '+ Ajouter un fichier' })).toBeInTheDocument()
  })

  it('retirer la seule version : la confirmation dit que le contrat n’aura plus de version', async () => {
    setup({ versions: ['1.0'] })
    const panel = await screen.findByRole('region', { name: 'Versions' })
    await userEvent.click(within(panel).getByRole('button', { name: 'Retirer la version 1.0' }))
    expect(within(screen.getByRole('dialog')).getByRole('alert')).toHaveTextContent('le contrat n’aura plus aucune version')
  })
})

describe('Diffusion sur la fiche (ticket a5207031)', () => {
  it('un format qui a son rendu montre la section Diffusion ; sinon, aucune section', async () => {
    setup({ shareable: true })
    const section = await screen.findByRole('region', { name: 'Diffusion' })
    expect(await within(section).findByText(/Aucun lien public/)).toBeInTheDocument()
    cleanup()
    setup({ shareable: false })
    await fileBlock('FICHIER_B')
    expect(screen.queryByRole('region', { name: 'Diffusion' })).toBeNull()
  })
})

// Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : fermer une fenêtre de
// saisie modifiée par « Annuler » le demande.
describe('Fiche d’un contrat de fichiers : fermer une fenêtre avec une saisie en cours', () => {
  const guardDialog = () => screen.queryByRole('dialog', { name: 'Modifications non enregistrées' })

  it('fichier modifié : « Rester » garde la saisie ; « Quitter sans enregistrer » ferme sans écrire', async () => {
    const calls = setup()
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: 'Modifier le fichier' }))
    const dialog = screen.getByRole('dialog', { name: 'Fichier FICHIER_B' })
    await userEvent.type(within(dialog).getByLabelText('Nom du fichier'), '_2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(within(guardDialog()!).getByText('Fichier FICHIER_B')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Rester' }))
    expect(within(dialog).getByLabelText('Nom du fichier')).toHaveValue('FICHIER_B_2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    await userEvent.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(calls).toHaveLength(0)
  })

  it('fichier : « Enregistrer et quitter » écrit puis ferme', async () => {
    const calls = setup()
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: 'Modifier le fichier' }))
    const dialog = screen.getByRole('dialog', { name: 'Fichier FICHIER_B' })
    await userEvent.type(within(dialog).getByLabelText('Nom du fichier'), '_2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(calls).toHaveLength(1)
    expect(calls[0]).toMatchObject({ path: `${SPEC_URL}/fichiers/fichier-b`, body: { name: 'FICHIER_B_2' } })
  })

  it('colonne : « Enregistrer et quitter » refusé laisse la fenêtre ouverte, saisie et erreur visibles', async () => {
    setup({ refuse: { error: 'contract_files_duplicate', detail: '1.0 · fichier-b · Code' } })
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: '+ Ajouter une colonne' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle colonne de FICHIER_B' })
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'Code')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(await within(dialog).findByText('« 1.0 · fichier-b · Code » apparaît deux fois.')).toBeInTheDocument()
    expect(guardDialog()).toBeNull()
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('Code')
  })

  it('aucune saisie, ou saisie revenue à la valeur de départ : « Annuler » ferme tout de suite', async () => {
    setup()
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: '+ Ajouter une colonne' }))
    let dialog = screen.getByRole('dialog', { name: 'Nouvelle colonne de FICHIER_B' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    await userEvent.click(within(fileB).getByRole('button', { name: '+ Ajouter une colonne' }))
    dialog = screen.getByRole('dialog', { name: 'Nouvelle colonne de FICHIER_B' })
    await userEvent.type(within(dialog).getByLabelText('Nom'), 'X')
    await userEvent.clear(within(dialog).getByLabelText('Nom'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('liste modifiée : « Annuler » le demande', async () => {
    setup()
    await fileBlock('FICHIER_B')
    await userEvent.click(screen.getByRole('button', { name: '+ Ajouter une liste' }))
    const dialog = screen.getByRole('dialog', { name: 'Nouvelle liste de valeurs' })
    await userEvent.type(within(dialog).getByLabelText('Nom de la liste'), 'États')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(guardDialog()).toBeInTheDocument()
  })

  it('case et valeur d’une règle modifiées : « Annuler » le demande', async () => {
    setup({ spec: rulesSpec(false, true) })
    const fileB = await fileBlock('FICHIER_B')
    await userEvent.click(within(fileB).getByRole('button', { name: 'Régler la valeur TYPE_2' }))
    let dialog = screen.getByRole('dialog', { name: 'TypeLigne = TYPE_2' })
    await userEvent.selectOptions(within(dialog).getByLabelText('Émise par'), 'Partie A')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(guardDialog()).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    await userEvent.click(await within(fileB).findByRole('button', { name: 'Régler Code pour TYPE_2' }))
    dialog = screen.getByRole('dialog', { name: 'Code quand TypeLigne = TYPE_2' })
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Doit rester vide' }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Annuler' }))
    expect(guardDialog()).toBeInTheDocument()
  })
})
