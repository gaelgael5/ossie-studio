import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { api } from '../apiClient'
import type { CartoGabarit, CartoGabaritTree } from '../apiClient'
import { UnsavedProvider } from '../referentiels/unsaved'
import { TypeProducers, capRefusal, nameRefusal, settingOf, toggleRelationProperty } from './TypeProducers'

// Epic bc81f597, ticket 28c8d16b : l'onglet « Producteurs de contenu » de la page d'un
// type. Le serveur est simulé : l'arbre, l'enregistrement (qui range `vus`) et un aperçu
// qui suit le réglage reçu.

const FLUX_OUT = { relation: 'flux', sens: 'sortantes' }
const FLUX_IN = { relation: 'flux', sens: 'entrantes' }
const SERT_OUT = { relation: 'sert', sens: 'sortantes' }

const TREE: CartoGabaritTree = {
  proprietes: [
    { nom: 'criticite', libelle: 'Criticité' },
    { nom: 'cout', libelle: 'Coût' },
  ],
  relations: [
    { ...FLUX_OUT, titre_relation: 'Flux', titre_calcule: 'Flux : transmet à', proprietes: [] },
    { ...FLUX_IN, titre_relation: 'Flux', titre_calcule: 'Flux : reçoit de', proprietes: [] },
  ],
}

interface Call {
  method: string
  path: string
  body?: unknown
}

/** Le serveur simulé : `state` tient les gabarits enregistrés. */
function serve(state: { gabarits: CartoGabarit[]; tree?: CartoGabaritTree }, calls: Call[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const body = init?.body ? JSON.parse(String(init.body)) : undefined
      calls.push({ method, path, body })
      const tree = state.tree ?? TREE
      let answer: unknown = {}
      if (path.endsWith('/gabarits/apercu')) {
        const reglage = (body.reglage ?? {}) as CartoGabarit
        const lines = ['# Portail (Application)']
        for (const c of tree.relations) {
          if (reglage.relations_decochees?.some((u) => u.relation === c.relation && u.sens === c.sens)) continue
          const custom = reglage.titres?.find((x) => x.relation === c.relation && x.sens === c.sens)?.titre
          lines.push(`## ${custom ?? c.titre_calcule}`)
          // Ticket 6991e1d8 : une ligne porte les propriétés cochées de la relation.
          const unchecked = reglage.proprietes_relation_decochees?.find((r) => r.relation === c.relation && r.sens === c.sens)
          const shown = c.proprietes.filter((p) => !unchecked?.proprietes.includes(p.nom)).map((p) => p.libelle)
          if (c.proprietes.length) lines.push(`- [CRM] ${shown.join(' ; ')}`)
        }
        const fiche = `${lines.join('\n')}\n`
        answer = { fiche, tokens: 12, chemin: `cartographie/generated/application/portail.${body.nom}.gab.md` }
      } else if (path.endsWith('/gabarits') && method === 'PUT') {
        const seen = { proprietes: tree.proprietes.map((p) => p.nom), relations: tree.relations.map((c) => ({ relation: c.relation, sens: c.sens })) }
        state.gabarits = (body.gabarits as CartoGabarit[]).map((g) => ({ ...g, vus: seen }))
        answer = { gabarits: state.gabarits, arbre: tree, revision: 'r1' }
      } else if (path.endsWith('/gabarits')) {
        answer = { gabarits: state.gabarits, arbre: tree }
      } else if (path.includes('/fiches/controle')) {
        // La forme rendue par le serveur : un compte par gabarit et le total.
        const count = { a_jour: 3, differentes: 0, manquantes: 0, en_trop: 0 }
        answer = { gabarits: [{ type: 'application', gabarit: 'indexation', ...count }], total: count }
      } else if (path.endsWith('/cartographie/objets')) {
        answer = {
          readonly: false,
          objects: [
            { ref: 'application/PORTAIL', key: 'PORTAIL', type: 'application', name: 'Portail', viewable: true },
            { ref: 'application/CACHE', key: 'CACHE', type: 'application', name: 'Caché', viewable: false },
            { ref: 'flux/F1', key: 'F1', type: 'flux', name: 'F1', viewable: true },
          ],
        }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(answer)) })
    }),
  )
}

function tab(readOnly = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = (
    <QueryClientProvider client={client}>
      <UnsavedProvider>
        <TypeProducers spaceId="S" branchId="B" slug="application" typeTitle="Application" readOnly={readOnly} />
      </UnsavedProvider>
    </QueryClientProvider>
  )
  return render(view)
}

const fiche = () => screen.getByLabelText('Aperçu de la fiche')
const checkbox = (name: string) => screen.getByRole('checkbox', { name })
const titleBox = (direction: string) =>
  screen.getByRole('textbox', { name: `Titre de la section Flux, ${direction}` })

async function addGabarit(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(screen.getByRole('button', { name: '+ Ajouter un gabarit' }))
  await user.type(screen.getByRole('textbox', { name: 'Nom du gabarit' }), name)
  await user.click(screen.getByRole('button', { name: 'Ajouter' }))
}

describe('Onglet « Producteurs de contenu » (ticket 28c8d16b)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('vide au départ : une phrase dit à quoi sert un gabarit', async () => {
    serve({ gabarits: [] }, [])
    tab()
    expect(await screen.findByText('Aucun gabarit : ce type ne produit pas de fiche.')).toBeInTheDocument()
    expect(screen.getByText(/dit quoi écrire dans la fiche Markdown de chaque objet/)).toBeInTheDocument()
  })

  it('critère 1 : le gabarit ajouté montre l’arbre entièrement coché et l’aperçu d’un objet', async () => {
    const calls: Call[] = []
    serve({ gabarits: [] }, calls)
    tab()
    const user = userEvent.setup()
    await screen.findByText('Aucun gabarit : ce type ne produit pas de fiche.')
    await addGabarit(user, 'indexation')
    for (const name of ['Criticité', 'Coût', 'l’objet est la source', 'l’objet est la cible']) {
      expect(checkbox(name)).toBeChecked()
    }
    expect(titleBox('l’objet est la source')).toHaveValue('Flux : transmet à')
    await waitFor(() => expect(fiche()).toHaveTextContent('## Flux : reçoit de'))
    expect(screen.getByText(/environ 12 tokens/)).toBeInTheDocument()
    // Seuls les objets du type dont la fiche peut être consultée sont proposés.
    const options = within(screen.getByRole('combobox', { name: 'Aperçu pour l’objet' })).getAllByRole('option')
    expect(options.map((o) => o.textContent)).toEqual(['Portail (PORTAIL)'])
    const preview = calls.filter((c) => c.path.endsWith('/apercu')).at(-1)!
    expect(preview.body).toEqual({ objet: 'PORTAIL', nom: 'indexation', reglage: {} })
  })

  it('critère 2 : une case décochée disparaît de l’aperçu, et le reste après enregistrement et rechargement', async () => {
    const calls: Call[] = []
    const state = { gabarits: [{ nom: 'indexation' }] as CartoGabarit[] }
    serve(state, calls)
    const first = tab()
    const user = userEvent.setup()
    await waitFor(() => expect(fiche()).toHaveTextContent('## Flux : reçoit de'))
    await user.click(checkbox('l’objet est la cible'))
    await waitFor(() => expect(fiche()).not.toHaveTextContent('reçoit de'))
    await user.click(screen.getByRole('button', { name: 'Enregistrer les gabarits' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')!.body).toEqual({
      gabarits: [{ nom: 'indexation', relations_decochees: [FLUX_IN] }],
    })
    first.unmount()
    tab()
    await waitFor(() => expect(checkbox('l’objet est la cible')).not.toBeChecked())
    expect(checkbox('l’objet est la source')).toBeChecked()
  })

  it('critère 3 : un titre modifié passe dans l’aperçu ; « Remettre le titre calculé » le rétablit', async () => {
    serve({ gabarits: [{ nom: 'indexation' }] }, [])
    tab()
    const user = userEvent.setup()
    await waitFor(() => expect(fiche()).toHaveTextContent('## Flux : transmet à'))
    await user.clear(titleBox('l’objet est la source'))
    await user.type(titleBox('l’objet est la source'), 'Envoie ses flux à')
    await waitFor(() => expect(fiche()).toHaveTextContent('## Envoie ses flux à'))
    await user.click(screen.getByRole('button', { name: 'Remettre le titre calculé' }))
    expect(titleBox('l’objet est la source')).toHaveValue('Flux : transmet à')
    await waitFor(() => expect(fiche()).toHaveTextContent('## Flux : transmet à'))
    expect(screen.queryByRole('button', { name: 'Remettre le titre calculé' })).not.toBeInTheDocument()
  })

  it('critère 4 : deux gabarits du même type se règlent indépendamment', async () => {
    const calls: Call[] = []
    serve({ gabarits: [{ nom: 'indexation' }, { nom: 'resume' }] }, calls)
    tab()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: 'resume' }))
    await user.click(checkbox('Coût'))
    await user.click(screen.getByRole('tab', { name: 'indexation' }))
    expect(checkbox('Coût')).toBeChecked()
    await user.click(checkbox('l’objet est la source'))
    await user.click(screen.getByRole('button', { name: 'Enregistrer les gabarits' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')!.body).toEqual({
      gabarits: [
        { nom: 'indexation', relations_decochees: [FLUX_OUT] },
        { nom: 'resume', proprietes_decochees: ['cout'] },
      ],
    })
  })

  it('critère 5 : un nom refusé affiche le refus sous le champ sans fermer la saisie', async () => {
    serve({ gabarits: [{ nom: 'indexation' }] }, [])
    tab()
    const user = userEvent.setup()
    await screen.findByRole('tab', { name: 'indexation' })
    await addGabarit(user, 'index.v2')
    expect(screen.getByRole('alert')).toHaveTextContent('ne contient pas de point')
    const field = screen.getByRole('textbox', { name: 'Nom du gabarit' })
    expect(field).toHaveValue('index.v2')
    await user.clear(field)
    await user.type(field, 'indexation')
    await user.click(screen.getByRole('button', { name: 'Ajouter' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Le type a déjà un gabarit « indexation ».')
    expect(screen.getAllByRole('tab')).toHaveLength(1)
  })

  it('supprimer un gabarit demande confirmation et prévient du retrait de ses fiches', async () => {
    const calls: Call[] = []
    serve({ gabarits: [{ nom: 'indexation' }] }, calls)
    tab()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Supprimer le gabarit indexation' }))
    expect(screen.getByText(/Ses fiches seront retirées de l’espace à la prochaine publication/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Supprimer' }))
    expect(screen.queryByRole('tab')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer les gabarits' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ gabarits: [] }))
  })

  it('critère 6 : sans droit d’écriture, l’onglet se lit sans se modifier', async () => {
    serve({ gabarits: [{ nom: 'indexation', proprietes_decochees: ['cout'] }] }, [])
    tab(true)
    await waitFor(() => expect(fiche()).toBeInTheDocument())
    expect(checkbox('Coût')).toBeDisabled()
    expect(checkbox('Coût')).not.toBeChecked()
    expect(titleBox('l’objet est la source')).toBeDisabled()
    for (const name of ['+ Ajouter un gabarit', 'Enregistrer les gabarits', 'Supprimer le gabarit indexation']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })

  it('critère 7 : un type de relation créé après le réglage apparaît coché et signalé comme nouveau', async () => {
    const tree: CartoGabaritTree = {
      ...TREE,
      relations: [...TREE.relations, { ...SERT_OUT, titre_relation: 'Sert', titre_calcule: 'Sert : sert', proprietes: [] }],
    }
    serve(
      {
        tree,
        gabarits: [{ nom: 'indexation', vus: { proprietes: ['criticite', 'cout'], relations: [FLUX_OUT, FLUX_IN] } }],
      },
      [],
    )
    tab()
    const sert = await screen.findByRole('group', { name: 'Sert' })
    expect(within(sert).getByRole('checkbox')).toBeChecked()
    expect(within(sert).getByText('nouveau')).toBeInTheDocument()
    expect(within(screen.getByRole('group', { name: 'Flux' })).queryByText('nouveau')).not.toBeInTheDocument()
  })

  it('critère 8 : un type sans relation permise ne montre que ses propriétés', async () => {
    serve({ tree: { ...TREE, relations: [] }, gabarits: [{ nom: 'indexation' }] }, [])
    tab()
    expect(await screen.findByRole('group', { name: 'Propriétés' })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Flux' })).not.toBeInTheDocument()
    expect(screen.getByText(/la fiche ne contient que ses propriétés/)).toBeInTheDocument()
  })
})

describe('Plafond de lignes par section (décision du 11/12/2026)', () => {
  afterEach(() => vi.unstubAllGlobals())

  const capBox = () => screen.getByRole('spinbutton', { name: 'Lignes au plus par section' })

  it('le plafond se règle dans le gabarit : l’aperçu le suit, l’enregistrement l’écrit', async () => {
    const calls: Call[] = []
    serve({ gabarits: [{ nom: 'indexation' }] }, calls)
    tab()
    const user = userEvent.setup()
    await waitFor(() => expect(fiche()).toHaveTextContent('## Flux : reçoit de'))
    // 200 par défaut : le champ vide le montre, rien ne part au serveur.
    expect(capBox()).toHaveValue(null)
    expect(capBox()).toHaveAttribute('placeholder', '200')
    await user.type(capBox(), '25')
    await waitFor(() =>
      expect(calls.filter((c) => c.path.endsWith('/apercu')).at(-1)!.body).toEqual({
        objet: 'PORTAIL',
        nom: 'indexation',
        reglage: { plafond_par_section: 25 },
      }),
    )
    await user.click(screen.getByRole('button', { name: 'Enregistrer les gabarits' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')!.body).toEqual({ gabarits: [{ nom: 'indexation', plafond_par_section: 25 }] })
  })

  it('un plafond qui n’est pas un entier positif est refusé sous le champ, sans enregistrement', async () => {
    serve({ gabarits: [{ nom: 'indexation', plafond_par_section: 50 }] }, [])
    tab()
    const user = userEvent.setup()
    await waitFor(() => expect(capBox()).toHaveValue(50))
    await user.clear(capBox())
    await user.type(capBox(), '0')
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Gabarit « indexation » : le nombre de lignes par section s’écrit en entier, au moins 1.',
    )
    expect(screen.getByRole('button', { name: 'Enregistrer les gabarits' })).toBeDisabled()
    // Vidé, le champ revient au plafond par défaut.
    await user.clear(capBox())
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enregistrer les gabarits' })).toBeEnabled()
  })

  it('capRefusal et settingOf suivent le serveur', () => {
    expect(capRefusal({ nom: 'g' }, 1)).toBeNull()
    expect(capRefusal({ nom: 'g', plafond_par_section: 1 }, 1)).toBeNull()
    for (const bad of [0, -2, 2.5]) {
      expect(capRefusal({ nom: 'g', plafond_par_section: bad }, 3)).toEqual({
        code: 'carto_gabarit_cap_invalid',
        args: { rank: 3, name: 'g', min: 1 },
      })
    }
    expect(settingOf({ nom: 'g', plafond_par_section: 200 })).toEqual({ nom: 'g' })
    expect(settingOf({ nom: 'g', plafond_par_section: 12 })).toEqual({ nom: 'g', plafond_par_section: 12 })
  })
})

describe('Propriétés d’une relation sur les lignes de la fiche (ticket 6991e1d8)', () => {
  afterEach(() => vi.unstubAllGlobals())

  const FLUX_PROPERTIES = [
    { nom: 'protocole', libelle: 'Protocole' },
    { nom: 'frequence', libelle: 'Fréquence' },
  ]
  const FLUX_TREE: CartoGabaritTree = {
    ...TREE,
    relations: TREE.relations.map((c) => ({ ...c, proprietes: FLUX_PROPERTIES })),
  }
  const OUT_GROUP = 'Propriétés de la relation écrites sur les lignes, Flux, l’objet est la source'
  const IN_GROUP = 'Propriétés de la relation écrites sur les lignes, Flux, l’objet est la cible'
  const group = (name: string) => screen.getByRole('group', { name })
  const inGroup = (name: string, property: string) => within(group(name)).getByRole('checkbox', { name: new RegExp(`^${property}`) })
  /** Le corps d'une section de l'aperçu simulé. */
  const section = (title: string) => (fiche().textContent ?? '').split(`## ${title}\n`)[1]?.split('\n')[0]

  it('critère 1 : sous chaque case cochée, les propriétés de la relation, cochées d’office', async () => {
    serve({ tree: FLUX_TREE, gabarits: [{ nom: 'application-llm' }] }, [])
    tab()
    await screen.findByRole('group', { name: OUT_GROUP })
    for (const name of [OUT_GROUP, IN_GROUP]) {
      expect(inGroup(name, 'Protocole')).toBeChecked()
      expect(inGroup(name, 'Fréquence')).toBeChecked()
    }
  })

  it('critères 2 et 3 : décocher « Protocole » côté source seulement ; l’aperçu suit, le fichier ne retient que la décochée', async () => {
    const calls: Call[] = []
    const state = { tree: FLUX_TREE, gabarits: [{ nom: 'application-llm' }] as CartoGabarit[] }
    serve(state, calls)
    const first = tab()
    const user = userEvent.setup()
    await waitFor(() => expect(section('Flux : transmet à')).toBe('- [CRM] Protocole ; Fréquence'))
    await user.click(inGroup(OUT_GROUP, 'Protocole'))
    await waitFor(() => expect(section('Flux : transmet à')).toBe('- [CRM] Fréquence'))
    expect(section('Flux : reçoit de')).toBe('- [CRM] Protocole ; Fréquence')
    const unchecked = [{ ...FLUX_OUT, proprietes: ['protocole'] }]
    expect(calls.filter((c) => c.path.endsWith('/apercu')).at(-1)!.body).toEqual({
      objet: 'PORTAIL',
      nom: 'application-llm',
      reglage: { proprietes_relation_decochees: unchecked },
    })
    await user.click(screen.getByRole('button', { name: 'Enregistrer les gabarits' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')!.body).toEqual({
      gabarits: [{ nom: 'application-llm', proprietes_relation_decochees: unchecked }],
    })
    first.unmount()
    tab()
    await waitFor(() => expect(inGroup(OUT_GROUP, 'Protocole')).not.toBeChecked())
    expect(inGroup(IN_GROUP, 'Protocole')).toBeChecked()
    expect(inGroup(OUT_GROUP, 'Fréquence')).toBeChecked()
  })

  it('une case décochée cache ses propriétés sans oublier ce qui y est décoché', async () => {
    const calls: Call[] = []
    serve({ tree: FLUX_TREE, gabarits: [{ nom: 'g', proprietes_relation_decochees: [{ ...FLUX_OUT, proprietes: ['frequence'] }] }] }, calls)
    tab()
    const user = userEvent.setup()
    await screen.findByRole('group', { name: OUT_GROUP })
    await user.click(checkbox('l’objet est la source'))
    expect(screen.queryByRole('group', { name: OUT_GROUP })).not.toBeInTheDocument()
    expect(group(IN_GROUP)).toBeInTheDocument()
    await user.click(checkbox('l’objet est la source'))
    expect(inGroup(OUT_GROUP, 'Fréquence')).not.toBeChecked()
    // Recochée, la propriété ne part plus au serveur : la case n'a plus rien de décoché.
    await user.click(inGroup(OUT_GROUP, 'Fréquence'))
    await user.click(screen.getByRole('button', { name: 'Enregistrer les gabarits' }))
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ gabarits: [{ nom: 'g' }] }))
  })

  it('critère 4 : une propriété ajoutée au flux depuis le réglage est cochée et signalée comme nouvelle', async () => {
    const vus = {
      proprietes: ['criticite', 'cout'],
      relations: [FLUX_OUT, FLUX_IN],
      proprietes_relation: [
        { ...FLUX_OUT, proprietes: ['protocole'] },
        { ...FLUX_IN, proprietes: ['protocole'] },
      ],
    }
    serve({ tree: FLUX_TREE, gabarits: [{ nom: 'g', vus }] }, [])
    tab()
    await screen.findByRole('group', { name: OUT_GROUP })
    for (const name of [OUT_GROUP, IN_GROUP]) {
      const frequency = inGroup(name, 'Fréquence').closest('label')!
      expect(inGroup(name, 'Fréquence')).toBeChecked()
      expect(within(frequency).getByText('nouveau')).toBeInTheDocument()
      expect(within(inGroup(name, 'Protocole').closest('label')!).queryByText('nouveau')).not.toBeInTheDocument()
    }
  })

  it('un `vus` réglé avant le ticket (sans la liste) signale toutes les propriétés de relation', async () => {
    serve({ tree: FLUX_TREE, gabarits: [{ nom: 'g', vus: { proprietes: ['criticite', 'cout'], relations: [FLUX_OUT, FLUX_IN] } }] }, [])
    tab()
    const out = await screen.findByRole('group', { name: OUT_GROUP })
    expect(within(out).getAllByText('nouveau')).toHaveLength(2)
  })

  it('settingOf ne garde que les cases qui ont une propriété décochée ; toggleRelationProperty règle une case', () => {
    expect(settingOf({ nom: 'g', proprietes_relation_decochees: [{ ...FLUX_IN, proprietes: [] }] })).toEqual({ nom: 'g' })
    const once = toggleRelationProperty({ nom: 'g' }, FLUX_OUT, 'protocole', false)
    expect(once.proprietes_relation_decochees).toEqual([{ ...FLUX_OUT, proprietes: ['protocole'] }])
    const twice = toggleRelationProperty(once, FLUX_IN, 'protocole', false)
    expect(twice.proprietes_relation_decochees).toEqual([
      { ...FLUX_OUT, proprietes: ['protocole'] },
      { ...FLUX_IN, proprietes: ['protocole'] },
    ])
    expect(toggleRelationProperty(twice, FLUX_OUT, 'protocole', true).proprietes_relation_decochees).toEqual([
      { ...FLUX_OUT, proprietes: [] },
      { ...FLUX_IN, proprietes: ['protocole'] },
    ])
  })
})

describe('Contrôle et « Tout régénérer » dans l’onglet (ticket 79eb7c44)', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('le contrôle porte sur les gabarits du type ; sans droit d’écriture, pas de « Tout régénérer »', async () => {
    const calls: Call[] = []
    serve({ gabarits: [{ nom: 'indexation' }] }, calls)
    const first = tab()
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Fiches produites sur la branche publiée' })
    expect(screen.getByRole('button', { name: 'Tout régénérer' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Contrôler les fiches' }))
    await waitFor(() => expect(calls.some((c) => c.path.includes('/fiches/controle'))).toBe(true))
    expect(calls.find((c) => c.path.includes('/fiches/controle'))!.path).toMatch(/\?type=application$/)
    expect(await screen.findByText('Les 3 fiches sont à jour.')).toBeInTheDocument()
    first.unmount()
    tab(true)
    await screen.findByRole('heading', { name: 'Fiches produites sur la branche publiée' })
    expect(screen.queryByRole('button', { name: 'Tout régénérer' })).toBeNull()
  })
})

describe('Règles de l’onglet', () => {
  it('nameRefusal suit les refus du serveur', () => {
    expect(nameRefusal('', [])?.code).toBe('carto_gabarit_name_empty')
    expect(nameRefusal('a.b', [])?.code).toBe('carto_gabarit_name_dot')
    expect(nameRefusal('Fiche', [])?.code).toBe('carto_gabarit_name_invalid')
    expect(nameRefusal('a-', [])?.code).toBe('carto_gabarit_name_invalid')
    expect(nameRefusal('x'.repeat(65), [])?.code).toBe('carto_gabarit_name_invalid')
    expect(nameRefusal('a', ['a'])).toEqual({ code: 'carto_gabarit_name_taken', args: { rank: 2, name: 'a' } })
    expect(nameRefusal('a-1', ['a'])).toBeNull()
  })

  it('settingOf retire `vus`, les listes vides et les titres vides', () => {
    expect(
      settingOf({
        nom: 'g',
        proprietes_decochees: [],
        relations_decochees: [FLUX_IN],
        titres: [{ ...FLUX_OUT, titre: '  ' }],
        vus: { proprietes: [], relations: [] },
      }),
    ).toEqual({ nom: 'g', relations_decochees: [FLUX_IN] })
  })
})

// Cause B (ticket a4bc300a) : le réglage en cours survit à une relecture des gabarits qui
// change ce qui est enregistré ; une frappe faite pendant l'envoi reste au retour.
describe('Producteurs de contenu : la saisie survit aux relectures', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })
  function tabLive() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <UnsavedProvider>
          <TypeProducers spaceId="S" branchId="B" slug="application" typeTitle="Application" readOnly={false} />
        </UnsavedProvider>
      </QueryClientProvider>,
    )
    return client
  }

  it('une écriture faite ailleurs ne remplace pas le titre saisi ; l’avis le dit', async () => {
    const state = { gabarits: [{ nom: 'indexation' }] as CartoGabarit[] }
    serve(state, [])
    const client = tabLive()
    const user = userEvent.setup()
    const box = await screen.findByRole('textbox', { name: 'Titre de la section Flux, l’objet est la source' })
    await user.clear(box)
    await user.type(box, 'Transmet')
    state.gabarits = [{ nom: 'indexation' }, { nom: 'archivage' }]
    await client.invalidateQueries({ queryKey: ['carto-gabarits'] })
    // La liste des gabarits est une seule valeur : la saisie reste entière, l'avis le dit.
    expect(await screen.findByText(/Ce type a été modifié ailleurs/)).toBeInTheDocument()
    expect(titleBox('l’objet est la source')).toHaveValue('Transmet')
    await user.click(screen.getByRole('button', { name: 'Recharger' }))
    expect(await screen.findByRole('tab', { name: 'archivage' })).toBeInTheDocument()
  })

  it('une frappe faite pendant l’envoi est encore là au retour', async () => {
    serve({ gabarits: [{ nom: 'indexation' }] }, [])
    let answer: (v: { gabarits: CartoGabarit[]; arbre: CartoGabaritTree; revision: null }) => void = () => {}
    const save = vi.spyOn(api, 'saveCartoGabarits').mockImplementation(() => new Promise((resolve) => (answer = resolve)))
    tabLive()
    const user = userEvent.setup()
    const box = await screen.findByRole('textbox', { name: 'Titre de la section Flux, l’objet est la source' })
    await user.clear(box)
    await user.type(box, 'Trans')
    await user.click(screen.getByRole('button', { name: 'Enregistrer les gabarits' }))
    await waitFor(() => expect(save).toHaveBeenCalled())
    await user.type(titleBox('l’objet est la source'), 'met')
    answer({ gabarits: save.mock.calls[0][3], arbre: TREE, revision: null })
    await screen.findByRole('button', { name: 'Enregistrer les gabarits' })
    expect(titleBox('l’objet est la source')).toHaveValue('Transmet')
    expect(screen.queryByText(/modifié ailleurs/)).toBeNull()
  })
})
