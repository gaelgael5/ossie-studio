import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { stringify } from 'yaml'
import { ReferentielsPage } from './ReferentielsPage'

vi.mock('../workspace', () => ({ useWorkspace: () => ({ spaceId: 's1', branchId: 'b1' }) }))

// L'éditeur de modèle (JSONJoy + Monaco) est remplacé par un double : un champ pour
// le YAML et un bouton qui simule une modification faite dans l'éditeur visuel.
const visualChange = { current: (m: Record<string, unknown>) => m }
vi.mock('../referentiels/SchemaEditor', () => ({
  default: ({
    text,
    parsed,
    readOnly,
    onVisual,
    onYaml,
  }: {
    text: string
    parsed: { ok: boolean; model?: Record<string, unknown>; message?: string }
    readOnly: boolean
    onVisual: (s: Record<string, unknown>) => void
    onYaml: (t: string) => void
  }) => (
    <div>
      <textarea aria-label="YAML" value={text} readOnly={readOnly} onChange={(e) => onYaml(e.target.value)} />
      {parsed.ok ? (
        <button type="button" onClick={() => onVisual(visualChange.current(parsed.model!))}>
          visuel
        </button>
      ) : (
        <p>illisible</p>
      )}
    </div>
  ),
}))

// Ticket 86c29891 : l'union des capacités gagnées sur les espaces (`space_capabilities`) et
// celles de l'espace regardé (`/api/spaces/s1/me`). `caps` null : la réponse par défaut.
const SPACE = { union: [] as string[], caps: null as string[] | null }
afterEach(() => {
  SPACE.union = []
  SPACE.caps = null
})

const BASE = '/api/spaces/s1/branches/b1/referentiels'
const MODEL = {
  title: 'Dégressifs',
  type: 'object',
  'x-key': ['pays', 'canal'],
  required: ['pays', 'canal', 'libelle'],
  properties: {
    pays: { type: 'string' },
    canal: { type: 'string' },
    libelle: { type: 'string' },
    paliers: {
      type: 'array',
      items: { type: 'object', properties: { montant_min: { type: 'number' }, reduction_pct: { type: 'integer' } } },
    },
  },
}
const DETAIL = {
  name: 'degressifs',
  title: 'Dégressifs',
  model: MODEL,
  model_yaml: stringify(MODEL),
  model_path: 'referentiels/degressifs/modele.schema.yaml',
  count: 318,
  unpublished: false,
  readonly: false,
}
const ICONS_MODEL = {
  title: 'Icônes',
  type: 'object',
  'x-key': ['code'],
  required: ['code', 'svg'],
  properties: { code: { type: 'string' }, libelle: { type: 'string' }, svg: { type: 'string', title: 'Tracé SVG (24x24)' } },
}
const ICONS_DETAIL = {
  ...DETAIL,
  name: 'icones',
  title: 'Icônes',
  model: ICONS_MODEL,
  model_yaml: stringify(ICONS_MODEL),
  model_path: 'referentiels/icones/modele.schema.yaml',
  count: 33,
}
const PREVIEW = {
  ok: true,
  model_problems: [],
  values: 318,
  valid: 318,
  removed: [{ property: 'libelle', values: 37 }],
  problems: [],
  problem_count: 0,
  duplicates: [],
}

function setup(
  url: string,
  options: { readonly?: boolean; capabilities?: string[]; deleteRefused?: boolean; deleteTargeted?: boolean; preview?: unknown; detail?: Record<string, unknown> } = {},
) {
  const calls: { method: string; path: string; body?: string }[] = []
  const capabilities = options.capabilities ?? ['referentiels:read', 'referentiels:write']
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ method, path, body: init?.body as string | undefined })
      let body: unknown = {}
      if (path === '/api/session') body = { authenticated: true, capabilities, space_capabilities: SPACE.union }
      else if (path === '/api/spaces/s1/me' && SPACE.caps) body = { capabilities: SPACE.caps }
      else if (path === BASE && method === 'GET')
        body = {
          readonly: options.readonly ?? false,
          referentiels: [
            { name: 'degressifs', title: 'Dégressifs', key: ['pays', 'canal'], tags: ['entreprise'], count: 318, unpublished: true },
            { name: 'tarifs', title: 'Tarifs', key: ['code'], tags: ['contrainte'], count: 3 },
          ],
        }
      else if (path === BASE) body = { ...DETAIL, name: 'tarifs', title: 'Tarifs' }
      else if (path === `${BASE}/degressifs/modele/apercu`) body = options.preview ?? PREVIEW
      else if (path === `${BASE}/degressifs/modele`) body = { ...DETAIL, model: JSON.parse(String(init?.body)).model }
      else if (path === `${BASE}/degressifs/valeurs`) body = { values: [{ pays: 'FR', canal: 'web' }], count: 1 }
      else if (path === `${BASE}/degressifs/valeurs/verification`)
        body = { ok: false, problems: [{ path: 'FR+web \u203a libelle', code: 'value_required', detail: '', index: 0, field: 'libelle' }] }
      else if (path === `${BASE}/degressifs/historique`)
        body = { commits: [{ sha: 'abcdef1234567890', author: 'Gael', date: '2026-11-24T08:00:00+00:00', message: 'référentiel : crée degressifs' }] }
      // Ticket e2518639 : suppression, refusée si un type de la cartographie y est lié.
      else if (path === `${BASE}/degressifs` && method === 'DELETE' && options.deleteRefused)
        return Promise.resolve({
          ok: false,
          status: 409,
          text: () => Promise.resolve(JSON.stringify({ error: 'referentiel_in_use', error_args: { name: 'degressifs', types: 'Application' } })),
        })
      // Ticket 6ee89aff : refusée aussi si un autre référentiel le vise par une contrainte.
      else if (path === `${BASE}/degressifs` && method === 'DELETE' && options.deleteTargeted)
        return Promise.resolve({
          ok: false,
          status: 409,
          text: () => Promise.resolve(JSON.stringify({ error: 'referentiel_targeted', error_args: { name: 'degressifs', referentiels: 'Clients, Tarifs' } })),
        })
      else if (path === `${BASE}/degressifs` && method === 'DELETE') body = { deleted: 'degressifs', revision: 'draft:9' }
      else if (path === `${BASE}/degressifs`) body = { ...DETAIL, readonly: options.readonly ?? false, ...options.detail }
      else if (path === `${BASE}/tarifs`) body = { ...DETAIL, name: 'tarifs', title: 'Tarifs' }
      // Ticket 95fec2d9 : le référentiel des icônes créé avant le genre « tracé SVG ».
      else if (path === `${BASE}/icones/modele`) body = { ...ICONS_DETAIL, model: JSON.parse(String(init?.body)).model }
      else if (path === `${BASE}/icones`) body = ICONS_DETAIL
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[url]}>
        <Routes>
          <Route path="/referentiels" element={<ReferentielsPage />} />
          <Route path="/referentiels/:name" element={<ReferentielsPage />} />
          <Route path="/referentiels/:name/parametrage" element={<ReferentielsPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => {
  vi.unstubAllGlobals()
  visualChange.current = (m) => m
})

describe('Référentiels — page et onglet Modèle (ticket 829a86a7)', () => {
  it('liste, puis création avec libellé et slug', async () => {
    const calls = setup('/referentiels')
    expect(await screen.findByText('Dégressifs')).toBeInTheDocument()
    expect(screen.getByText('318 valeurs')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: '+ Nouveau référentiel' }))
    const dialog = screen.getByRole('dialog')
    await user.type(within(dialog).getByLabelText('Libellé'), 'Grille tarifaire')
    expect(within(dialog).getByLabelText('Slug')).toHaveValue('grille-tarifaire')
    await user.click(within(dialog).getByRole('button', { name: 'Créer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === BASE)).toBe(true))
    expect(JSON.parse(calls.find((c) => c.method === 'POST' && c.path === BASE)!.body!)).toEqual({
      label: 'Grille tarifaire',
      slug: 'grille-tarifaire',
    })
  })

  it('bandeau de la clé, réordonnée, puis enregistrement', async () => {
    const calls = setup('/referentiels/degressifs/parametrage')
    expect(await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })).toBeInTheDocument()
    const bar = screen.getByRole('region', { name: 'Clé' })
    expect(within(bar).getAllByText('CLÉ')).toHaveLength(2)
    const user = userEvent.setup()
    await user.click(within(bar).getByRole('button', { name: 'Descendre pays' }))
    expect((screen.getByLabelText('YAML') as HTMLTextAreaElement).value).toMatch(/x-key:\n {2}- canal\n {2}- pays/)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    const sent = JSON.parse(calls.find((c) => c.method === 'PUT')!.body!)
    expect(sent.model['x-key']).toEqual(['canal', 'pays'])
  })

  it('une propriété de la clé ne se supprime pas depuis l’éditeur visuel', async () => {
    setup('/referentiels/degressifs/parametrage')
    await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
    visualChange.current = (m) => {
      const properties = { ...(m.properties as Record<string, unknown>) }
      delete properties.canal
      return { ...m, properties }
    }
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect(screen.getByRole('alert')).toHaveTextContent('« canal » est dans la clé')
    // Le modèle n'a pas bougé : rien à enregistrer.
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('aperçu de l’effet sur les valeurs avant d’enregistrer', async () => {
    const calls = setup('/referentiels/degressifs/parametrage')
    await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
    visualChange.current = (m) => {
      const properties = { ...(m.properties as Record<string, unknown>) }
      delete properties.libelle
      return { ...m, properties, required: ['pays', 'canal'] }
    }
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect(await screen.findByText('Retirer « libelle » la retirerait de 37 valeur(s).')).toBeInTheDocument()
    expect(calls.some((c) => c.path === `${BASE}/degressifs/modele/apercu`)).toBe(true)
  })

  it('aperçu : une propriété renommée, même imbriquée, est annoncée (ticket fdc18553)', async () => {
    setup('/referentiels/degressifs/parametrage', {
      preview: {
        ...PREVIEW,
        removed: [],
        renamed: [
          { from: 'libelle', to: 'nom', values: 37 },
          { from: 'adresse › rue', to: 'adresse › voie', values: 12 },
        ],
      },
    })
    await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
    visualChange.current = (m) => ({ ...m, title: 'Dégressifs modifiés' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect(
      await screen.findByText('« libelle » devient « nom » : 37 valeur(s) gardent leur donnée sous le nouveau nom.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('« adresse › rue » devient « adresse › voie » : 12 valeur(s) gardent leur donnée sous le nouveau nom.'),
    ).toBeInTheDocument()
  })

  it('modèle invalide : chaque problème dit où et quoi (ticket c7407566)', async () => {
    setup('/referentiels/degressifs/parametrage', {
      preview: {
        ...PREVIEW,
        ok: false,
        model_problems: [
          { path: 'Subscriptions[]', code: 'property_ref_unsupported', detail: '#/$defs/Subscription' },
          { path: 'vide', code: 'property_type_unsupported', detail: '' },
          { path: '', code: 'code_inconnu', detail: '' },
        ],
      },
    })
    await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
    visualChange.current = (m) => ({ ...m, title: 'Dégressifs modifiés' })
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect(await screen.findByText('Modèle invalide : 3 problème(s).')).toBeInTheDocument()
    const items = screen.getAllByRole('listitem').map((li) => li.textContent)
    expect(items).toContain(
      'Subscriptions[] : les références (#/$defs/Subscription) et les définitions ne sont pas prises en charge dans un référentiel : décrivez l’objet directement à cet endroit (type Objet, avec ses champs)',
    )
    expect(items).toContain('vide : aucun type : choisissez texte, entier, nombre, booléen, objet ou liste')
    expect(items).toContain('Modèle : problème « code_inconnu »')
  })

  it('YAML illisible : signalé, saisie gardée, enregistrement bloqué', async () => {
    setup('/referentiels/degressifs/parametrage')
    await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
    const yaml = screen.getByLabelText('YAML') as HTMLTextAreaElement
    const user = userEvent.setup()
    await user.clear(yaml)
    await user.type(yaml, 'type: object[[properties: [[')
    expect(screen.getByText('illisible')).toBeInTheDocument()
    expect(yaml.value).toBe('type: object[properties: [')
    expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('lecture seule : ni création ni enregistrement', async () => {
    setup('/referentiels/degressifs/parametrage', { readonly: true })
    expect(await screen.findByText('lecture seule')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '+ Nouveau référentiel' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })

  describe('droits de l’espace courant (ticket 86c29891)', () => {
    const READ = ['referentiels:read']
    const UNION = ['referentiels:read', 'referentiels:write']

    it('écrire ailleurs ne donne pas « + Nouveau référentiel » ici', async () => {
      // Contributrice sur un autre espace (union de la session), lectrice sur celui-ci.
      SPACE.union = UNION
      SPACE.caps = READ
      setup('/referentiels/degressifs/parametrage', { capabilities: ['referentiels:read'] })
      await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
      expect(screen.queryByRole('button', { name: '+ Nouveau référentiel' })).not.toBeInTheDocument()
    })

    it('écrire ici donne « + Nouveau référentiel »', async () => {
      SPACE.union = UNION
      SPACE.caps = UNION
      setup('/referentiels/degressifs/parametrage', { capabilities: ['referentiels:read'] })
      expect(await screen.findByRole('button', { name: '+ Nouveau référentiel' })).toBeInTheDocument()
    })
  })

  it('sans le droit de modifier : consultation seule', async () => {
    setup('/referentiels/degressifs/parametrage', { capabilities: ['referentiels:read'] })
    await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
    expect(screen.queryByRole('button', { name: '+ Nouveau référentiel' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier la clé' })).not.toBeInTheDocument()
  })

  it('onglet Historique : les commits publiés', async () => {
    setup('/referentiels/degressifs/parametrage')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: 'Historique' }))
    expect(await screen.findByText('référentiel : crée degressifs')).toBeInTheDocument()
    expect(screen.getByText('abcdef123456')).toBeInTheDocument()
  })

  it('valeurs à l’ouverture : compteur d’erreurs, aucun onglet de paramétrage', async () => {
    setup('/referentiels/degressifs')
    expect(await screen.findByText('1 erreur')).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Modèle' })).not.toBeInTheDocument()
  })
})

describe('Référentiels — liste filtrable, valeurs et paramétrage (ticket aa65d9aa)', () => {
  it('le filtre garde les référentiels dont le libellé ou le nom correspond, sans casse ni accents', async () => {
    setup('/referentiels')
    await screen.findByText('Dégressifs')
    const user = userEvent.setup()
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer les référentiels' }), 'DEGRESSIF')
    expect(screen.getByText('Dégressifs')).toBeInTheDocument()
    expect(screen.queryByText('Tarifs')).not.toBeInTheDocument()
    await user.clear(screen.getByRole('searchbox'))
    await user.type(screen.getByRole('searchbox'), 'zzz')
    expect(screen.getByText('Aucun référentiel ne correspond.')).toBeInTheDocument()
  })

  it('le crayon ouvre le paramétrage, « ← Valeurs » revient aux valeurs', async () => {
    setup('/referentiels/degressifs')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('link', { name: 'Paramétrer Dégressifs' }))
    expect(await screen.findByRole('tab', { name: 'Modèle' })).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: '← Valeurs' }))
    await waitFor(() => expect(screen.queryByRole('tab', { name: 'Modèle' })).not.toBeInTheDocument())
  })

  it('sans le droit de modifier : pas de crayon', async () => {
    setup('/referentiels/degressifs', { capabilities: ['referentiels:read'] })
    await screen.findByText('Dégressifs')
    expect(screen.queryByRole('link', { name: 'Paramétrer Dégressifs' })).not.toBeInTheDocument()
  })
})

describe('Référentiels — aller sur Imports avec un modèle non enregistré (bug 9cf80cdb)', () => {
  const modify = async () => {
    expect(await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })).toBeInTheDocument()
    await userEvent.setup().click(within(screen.getByRole('region', { name: 'Clé' })).getByRole('button', { name: 'Descendre pays' }))
  }

  it('la fenêtre le demande ; Rester garde l’onglet Modèle et la modification', async () => {
    setup('/referentiels/degressifs/parametrage')
    await modify()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: /Imports/ }))
    expect(screen.getByRole('dialog', { name: 'Modifications non enregistrées' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rester' }))
    expect(screen.getByRole('tab', { name: /Modèle/ })).toHaveAttribute('aria-selected', 'true')
    expect((screen.getByLabelText('YAML') as HTMLTextAreaElement).value).toMatch(/x-key:\n {2}- canal\n {2}- pays/)
  })

  it('Enregistrer et continuer : le modèle est enregistré, puis Imports s’ouvre', async () => {
    const calls = setup('/referentiels/degressifs/parametrage')
    await modify()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: /Imports/ }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer et continuer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    await waitFor(() => expect(screen.getByRole('tab', { name: /Imports/ })).toHaveAttribute('aria-selected', 'true'))
  })

  it('Continuer sans enregistrer : le modèle revient à la version enregistrée', async () => {
    const calls = setup('/referentiels/degressifs/parametrage')
    await modify()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: /Imports/ }))
    await user.click(screen.getByRole('button', { name: 'Continuer sans enregistrer' }))
    expect(screen.getByRole('tab', { name: /Imports/ })).toHaveAttribute('aria-selected', 'true')
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    await user.click(screen.getByRole('tab', { name: /Modèle/ }))
    expect((screen.getByLabelText('YAML') as HTMLTextAreaElement).value).toMatch(/x-key:\n {2}- pays\n {2}- canal/)
  })

  it('l’Historique ne dépend pas du modèle non enregistré : pas de fenêtre', async () => {
    setup('/referentiels/degressifs/parametrage')
    await modify()
    await userEvent.setup().click(screen.getByRole('tab', { name: 'Historique' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('Référentiels — tags (ticket 43478978)', () => {
  it('les tags s’affichent dans la liste et la filtrent', async () => {
    setup('/referentiels')
    expect(await screen.findByText('Dégressifs')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filtrer par tag' }), 'contrainte')
    expect(screen.queryByText('Dégressifs')).not.toBeInTheDocument()
    expect(screen.getByText('Tarifs')).toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Filtrer par tag' }), '')
    expect(screen.getByText('Dégressifs')).toBeInTheDocument()
  })

  it('ajouter et retirer un tag dans le modèle, puis enregistrer', async () => {
    const calls = setup('/referentiels/degressifs/parametrage')
    const bar = await screen.findByRole('region', { name: 'Tags' })
    expect(within(bar).getByText('aucun tag')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.type(within(bar).getByRole('textbox', { name: 'Nouveau tag' }), 'Contrainte{Enter}')
    await user.type(within(bar).getByRole('textbox', { name: 'Nouveau tag' }), 'contrainte')
    expect(within(bar).getByText('Ce tag est déjà là.')).toBeInTheDocument()
    expect(within(bar).getByRole('button', { name: 'Ajouter' })).toBeDisabled()
    await user.clear(within(bar).getByRole('textbox', { name: 'Nouveau tag' }))
    await user.type(within(bar).getByRole('textbox', { name: 'Nouveau tag' }), 'entreprise')
    await user.click(within(bar).getByRole('button', { name: 'Ajouter' }))
    await user.click(within(bar).getByRole('button', { name: 'Retirer le tag Contrainte' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/degressifs/modele`)).toBe(true))
    const saved = JSON.parse(calls.find((c) => c.method === 'PUT' && c.path === `${BASE}/degressifs/modele`)!.body!)
    expect(saved.model['x-tags']).toEqual(['entreprise'])
    expect(saved.model['x-key']).toEqual(['pays', 'canal'])
  })
})

describe('Référentiels — icônes existantes en tracé SVG (ticket 95fec2d9)', () => {
  it('le modèle des icônes propose l’affichage en icônes ; rien n’est écrit avant « Enregistrer »', async () => {
    const calls = setup('/referentiels/icones/parametrage')
    const note = await screen.findByRole('note')
    expect(note).toHaveTextContent('La propriété « svg » contient les tracés des icônes')
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    const user = userEvent.setup()
    await user.click(within(note).getByRole('button', { name: 'Afficher en icônes' }))
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect((screen.getByLabelText('YAML') as HTMLTextAreaElement).value).toMatch(/svg:\n {4}type: string\n {4}title: Tracé SVG \(24x24\)\n {4}format: svg-path/)
    expect(calls.some((c) => c.method === 'PUT')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/icones/modele`)).toBe(true))
    const saved = JSON.parse(calls.find((c) => c.method === 'PUT' && c.path === `${BASE}/icones/modele`)!.body!)
    expect(saved.model.properties.svg).toEqual({ type: 'string', title: 'Tracé SVG (24x24)', format: 'svg-path' })
  })

  it('un autre référentiel : pas de proposition', async () => {
    setup('/referentiels/degressifs/parametrage')
    await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })
})

describe('Référentiels — liste des imports sous celle des référentiels (ticket 645e7995)', () => {
  it('onglet Imports : la liste est dans la colonne de gauche, sous les référentiels ; absente des autres onglets', async () => {
    setup('/referentiels/degressifs/parametrage')
    expect(await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'Imports' })).not.toBeInTheDocument()
    const user = userEvent.setup()
    await user.click(screen.getByRole('tab', { name: /Imports/ }))
    const list = await screen.findByRole('complementary', { name: 'Imports' })
    const side = screen.getByRole('complementary', { name: 'Référentiels' }).parentElement!
    expect(side).toContainElement(list)
    expect(screen.getByRole('complementary', { name: 'Référentiels' }).compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    await user.click(screen.getByRole('tab', { name: /Historique/ }))
    expect(screen.queryByRole('complementary', { name: 'Imports' })).not.toBeInTheDocument()
  })
})

describe('Référentiels — supprimer un référentiel (ticket e2518639)', () => {
  it('dans le paramétrage : confirmation, suppression, retour à la liste', async () => {
    const calls = setup('/referentiels/degressifs/parametrage')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer le référentiel' }))
    expect(screen.getByText(/Supprimer « Dégressifs », ses valeurs et ses imports/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.path === `${BASE}/degressifs`)).toBe(true))
    expect(await screen.findByText('Choisissez un référentiel', { exact: false })).toBeInTheDocument()
    // Le référentiel supprimé n'est plus relu.
    const deleted = calls.findIndex((c) => c.method === 'DELETE' && c.path === `${BASE}/degressifs`)
    expect(calls.slice(deleted + 1).some((c) => c.method === 'GET' && c.path === `${BASE}/degressifs`)).toBe(false)
  })

  it('lié par un type de la cartographie : le refus nomme le type, rien ne change', async () => {
    setup('/referentiels/degressifs/parametrage', { deleteRefused: true })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer le référentiel' }))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    expect(await screen.findByText(/Suppression refusée.*Application/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Dégressifs' })).toBeInTheDocument()
  })

  it('visé par un autre référentiel : le refus nomme les référentiels qui le visent, rien ne change (ticket 6ee89aff)', async () => {
    setup('/referentiels/degressifs/parametrage', { deleteTargeted: true })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer le référentiel' }))
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    expect(await screen.findByText(/Suppression refusée : d’autres référentiels le visent.*Clients, Tarifs/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Dégressifs' })).toBeInTheDocument()
  })

  it('sans le droit d’écrire : pas de bouton', async () => {
    setup('/referentiels/degressifs', { capabilities: ['referentiels:read'] })
    await screen.findByRole('heading', { name: 'Dégressifs' })
    expect(screen.queryByRole('button', { name: 'Supprimer le référentiel' })).toBeNull()
  })
})

describe('Référentiels — bouton Aide (ticket 2557e78c)', () => {
  it('liste seule : l’aide de la liste ; un référentiel ouvert : l’aide de sa fiche', async () => {
    setup('/referentiels')
    const listHelp = await screen.findByRole('link', { name: 'Aide' })
    expect(listHelp).toHaveAttribute('href', 'https://github.com/gaelgael5/ossie-studio/wiki/R%C3%A9f%C3%A9rentiels')
  })

  it('dans la fiche d’un référentiel, une seule aide : celle de la fiche', async () => {
    setup('/referentiels/degressifs')
    await screen.findByRole('heading', { name: 'Dégressifs' })
    const links = screen.getAllByRole('link', { name: 'Aide' })
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', 'https://github.com/gaelgael5/ossie-studio/wiki/Fiche-r%C3%A9f%C3%A9rentiel')
  })
})

describe('Référentiels — label (`x-label`, ticket 16802124)', () => {
  const sentModel = (calls: { method: string; path: string; body?: string }[]) =>
    JSON.parse(calls.find((c) => c.method === 'PUT' && c.path === `${BASE}/degressifs/modele`)!.body!).model
  const yamlText = () => (screen.getByLabelText('YAML') as HTMLTextAreaElement).value
  const withoutLabel = (m: Record<string, unknown>) => Object.fromEntries(Object.entries(m).filter(([k]) => k !== 'x-label'))

  it('choisir le label parmi les propriétés simples, puis enregistrer : le modèle porte x-label', async () => {
    const calls = setup('/referentiels/degressifs/parametrage')
    const bar = await screen.findByRole('region', { name: 'Label' })
    const select = within(bar).getByRole('combobox', { name: 'Label' })
    expect(select).toHaveDisplayValue('Aucun (la clé s’affiche)')
    // Les propriétés simples seulement : pas la liste d'objets `paliers`.
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['Aucun (la clé s’affiche)', 'pays', 'canal', 'libelle'])
    const user = userEvent.setup()
    await user.selectOptions(select, 'libelle')
    expect(yamlText()).toMatch(/\nx-label: libelle\n/)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT' && c.path === `${BASE}/degressifs/modele`)).toBe(true))
    expect(sentModel(calls)['x-label']).toBe('libelle')
    expect(sentModel(calls)['x-key']).toEqual(['pays', 'canal'])
  })

  it('« Aucun » retire x-label du modèle', async () => {
    setup('/referentiels/degressifs/parametrage')
    const select = within(await screen.findByRole('region', { name: 'Label' })).getByRole('combobox', { name: 'Label' })
    const user = userEvent.setup()
    await user.selectOptions(select, 'libelle')
    await user.selectOptions(select, 'Aucun (la clé s’affiche)')
    expect(yamlText()).not.toMatch(/x-label/)
  })

  it('une modification dans l’éditeur visuel garde le label ; un renommage le fait suivre', async () => {
    setup('/referentiels/degressifs/parametrage')
    const select = within(await screen.findByRole('region', { name: 'Label' })).getByRole('combobox', { name: 'Label' })
    const user = userEvent.setup()
    await user.selectOptions(select, 'libelle')
    // L'éditeur visuel ignore les mots-clés x- : il renvoie le modèle sans x-label.
    visualChange.current = (m) => ({ ...withoutLabel(m), title: 'Dégressifs modifiés' })
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect(yamlText()).toMatch(/\nx-label: libelle\n/)
    visualChange.current = (m) => {
      const entries = Object.entries(m.properties as Record<string, unknown>)
      const properties = Object.fromEntries(entries.map(([k, v]) => [k === 'libelle' ? 'intitule' : k, v]))
      return { ...withoutLabel(m), properties }
    }
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect(yamlText()).toMatch(/\nx-label: intitule\n/)
    expect(select).toHaveDisplayValue('intitule')
  })

  it('la propriété du label ne se supprime pas depuis l’éditeur visuel (même règle que la clé)', async () => {
    setup('/referentiels/degressifs/parametrage')
    const select = within(await screen.findByRole('region', { name: 'Label' })).getByRole('combobox', { name: 'Label' })
    const user = userEvent.setup()
    await user.selectOptions(select, 'libelle')
    visualChange.current = (m) => {
      const properties = { ...(m.properties as Record<string, unknown>) }
      delete properties.libelle
      return { ...m, properties, required: ['pays', 'canal'] }
    }
    await user.click(screen.getByRole('button', { name: 'visuel' }))
    expect(screen.getByRole('alert')).toHaveTextContent('« libelle » est le label : choisissez un autre label (ou Aucun) avant de la supprimer.')
    expect(yamlText()).toMatch(/\n {2}libelle:/)
  })

  it('label refusé par le serveur : le problème dit quoi corriger', async () => {
    setup('/referentiels/degressifs/parametrage', {
      preview: {
        ...PREVIEW,
        ok: false,
        model_problems: [{ path: 'x-label › paliers', code: 'label_property_not_simple', detail: '' }],
      },
    })
    await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
    visualChange.current = (m) => ({ ...m, title: 'Dégressifs modifiés' })
    await userEvent.setup().click(screen.getByRole('button', { name: 'visuel' }))
    expect(await screen.findByText('Modèle invalide : 1 problème(s).')).toBeInTheDocument()
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toContain(
      'x-label › paliers : le label doit être une propriété simple (texte, nombre ou booléen)',
    )
  })
})

describe('Référentiels — contrainte vers un autre référentiel (ticket f3363062)', () => {
  it('un modèle venu de Git qui vise un référentiel absent est signalé (critère 8)', async () => {
    setup('/referentiels/degressifs/parametrage', {
      detail: { constraint_problems: [{ path: 'paliers[] › fournisseur', code: 'constraint_target_unknown', detail: 'fantome' }] },
    })
    const alert = await screen.findByText('Ce modèle vise un référentiel qui ne peut pas l’être : corrigez-le avant d’enregistrer.')
    expect(alert.closest('[role="alert"]')).toHaveTextContent('paliers[] › fournisseur : le référentiel visé « fantome » n’existe pas')
  })

  it('enum et contrainte sur un même champ : le refus dit quoi corriger (critère 6)', async () => {
    setup('/referentiels/degressifs/parametrage', {
      preview: {
        ...PREVIEW,
        ok: false,
        model_problems: [{ path: 'paliers[] › canal', code: 'constraint_with_enum', detail: 'canaux' }],
      },
    })
    await screen.findByText('referentiels/degressifs/modele.schema.yaml', { exact: false })
    visualChange.current = (m) => ({ ...m, title: 'Dégressifs modifiés' })
    await userEvent.setup().click(screen.getByRole('button', { name: 'visuel' }))
    expect(await screen.findByText('Modèle invalide : 1 problème(s).')).toBeInTheDocument()
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toContain(
      'paliers[] › canal : ce champ a une liste de valeurs (enum) et une contrainte vers « canaux » : retirez l’enum, la liste de choix vient du référentiel',
    )
  })
})
