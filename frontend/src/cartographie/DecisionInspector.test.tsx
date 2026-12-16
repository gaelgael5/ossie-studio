import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DecisionInspector } from './DecisionInspector'
import type { DmnElement, DmnElementProperties, DmnModelProperties, DmnSelectedElement } from './urbanDmn'

// La grille de propriétés d'Ossie pour l'éditeur DMN (ticket dd4e4967), avec un composant
// simulé : il garde le modèle et applique l'API de propriétés comme le vrai (refus sans rien
// écrire, chaque écriture comptée comme une modification).

const FEEL = 'https://www.omg.org/spec/DMN/20230324/FEEL/'
const BFEEL = 'https://www.omg.org/spec/DMN/20230324/B-FEEL/'

class FakeModel {
  model: DmnModelProperties = {
    nom: 'Remise',
    description: '',
    langageExpression: FEEL,
    langageExpressionLibelle: 'FEEL',
    espaceDeNoms: 'https://exemple.org/remise',
  }
  elements: Record<string, DmnElementProperties> = {
    Decision_1: {
      elementId: 'Decision_1',
      nature: 'decision',
      champs: ['nom', 'description', 'typeDonnee', 'question', 'reponsesAdmises'],
      nom: 'Tarif',
      description: 'Le tarif',
      typeDonnee: 'number',
      question: 'Quel tarif ?',
      reponsesAdmises: '',
    },
    Input_1: {
      elementId: 'Input_1',
      nature: 'inputData',
      champs: ['nom', 'description', 'typeDonnee'],
      nom: 'Client',
      description: '',
      typeDonnee: 'string',
    },
  }
  writes: unknown[] = []
  readOnly = false

  element(): DmnElement {
    return {
      getElementProperties: (id: string) => {
        const found = this.elements[id]
        if (!found) throw Object.assign(new Error(`inconnu ${id}`), { code: 'element_inconnu' })
        return { ...found }
      },
      setElementProperties: (id: string, patch: Record<string, string>) => {
        if (this.readOnly) throw Object.assign(new Error('lecture seule'), { code: 'lecture_seule' })
        if (patch.nom === '') throw Object.assign(new Error('le nom ne peut pas être vide'), { code: 'valeur_invalide' })
        this.writes.push(['element', id, patch])
        this.elements[id] = { ...this.elements[id]!, ...patch }
        return true
      },
      getModelProperties: () => ({ ...this.model }),
      setModelProperties: (patch: Partial<DmnModelProperties>) => {
        this.writes.push(['model', patch])
        this.model = { ...this.model, ...patch }
        if (patch.langageExpression) this.model.langageExpressionLibelle = patch.langageExpression === BFEEL ? 'B-FEEL' : 'FEEL'
        return true
      },
      getPropertyChoices: () => ({
        typesDeDonnee: [
          { id: 'string', libelle: 'string', origine: 'feel' as const },
          { id: 'number', libelle: 'number', origine: 'feel' as const },
          { id: 'tMontant', libelle: 'tMontant', origine: 'modele' as const },
        ],
        langagesExpression: [
          { libelle: 'FEEL', uri: FEEL },
          { libelle: 'B-FEEL', uri: BFEEL },
        ],
      }),
      setElementReference: (id: string, objet: { cle: string; type?: string; nom?: string }) => {
        this.writes.push(['reference', id, objet])
        const current = this.elements[id]!
        this.elements[id] = { ...current, nom: objet.nom ?? current.nom, reference: { cle: objet.cle, type: objet.type } }
      },
    } as unknown as DmnElement
  }
}

const OBJECTS = [
  { cle: 'OBJ-CLIENT', nom: 'Client final', type: 'document-metier', ref: 'document-metier/OBJ-CLIENT', element: 'inputData', icone: '', description: '' },
  { cle: 'OBJ-PANIER', nom: 'Panier', type: 'document-metier', ref: 'document-metier/OBJ-PANIER', element: 'inputData', icone: '', description: '' },
]
let attachable: typeof OBJECTS = OBJECTS
const calls: string[] = []

beforeEach(() => {
  attachable = OBJECTS
  calls.length = 0
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      calls.push(url)
      const body = { element: 'inputData', objets: attachable, archimate: [], types: [{ slug: 'document-metier', title: 'Document métier', archimate: 'BusinessObject' }], tous: true }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
})
afterEach(() => vi.unstubAllGlobals())

const selected = (elementId: string, nature: string, nom: string): DmnSelectedElement => ({ elementId, nature, nom })

function setup(fake: FakeModel, selection: DmnSelectedElement[] = [], readOnly = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  let revision = 0
  const ui = (sel: DmnSelectedElement[]) => (
    <QueryClientProvider client={client}>
      <DecisionInspector
        element={fake.element()}
        selection={sel}
        revision={revision}
        readOnly={readOnly}
        spaceId="s1"
        branchId="b1"
        decisionKey="DMN-REMISE"
      />
    </QueryClientProvider>
  )
  const view = render(ui(selection))
  return {
    /** Ce que fait la page à chaque `urban-dmn-change` (et à un changement de sélection). */
    changed(sel: DmnSelectedElement[] = selection) {
      revision += 1
      view.rerender(ui(sel))
    },
  }
}

describe('Grille de propriétés d’une décision (ticket dd4e4967)', () => {
  it('sans sélection : les propriétés du modèle (critère 1)', () => {
    setup(new FakeModel())
    const panel = screen.getByRole('region', { name: 'Propriétés du modèle' })
    expect(within(panel).getByRole('button', { name: 'Modifier Nom' })).toHaveTextContent('Remise')
    expect(within(panel).getByRole('button', { name: 'Modifier Langage d’expression' })).toHaveTextContent('FEEL')
    expect(within(panel).getByRole('button', { name: 'Modifier Espace de noms' })).toHaveTextContent('https://exemple.org/remise')
  })

  it('sans sélection : la description du modèle (`description` du `definitions`, ticket 000d3a27) se lit et s’écrit', async () => {
    const fake = new FakeModel()
    fake.model = { ...fake.model, description: 'Écrite par un autre outil' }
    const page = setup(fake)
    const panel = () => screen.getByRole('region', { name: 'Propriétés du modèle' })
    expect(within(panel()).getByRole('button', { name: 'Modifier Description' })).toHaveTextContent('Écrite par un autre outil')
    const user = userEvent.setup()
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Description' }))
    const box = within(panel()).getByRole('textbox', { name: 'Description' })
    await user.tripleClick(box)
    await user.keyboard('Remise des lecteurs fidèles{Enter}')
    await waitFor(() => expect(fake.writes).toEqual([['model', { description: 'Remise des lecteurs fidèles' }]]))
    page.changed()
    expect(within(panel()).getByRole('button', { name: 'Modifier Description' })).toHaveTextContent('Remise des lecteurs fidèles')
  })

  it('sans sélection, lecture seule : la description du modèle sans édition (ticket 000d3a27)', () => {
    const fake = new FakeModel()
    fake.model = { ...fake.model, description: 'Remise des lecteurs fidèles' }
    setup(fake, [], true)
    const panel = screen.getByRole('region', { name: 'Propriétés du modèle' })
    expect(within(panel).getByText('Remise des lecteurs fidèles')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
  })

  it('une décision : ses champs dans l’ordre ; changer le nom écrit au composant (critère 2)', async () => {
    const fake = new FakeModel()
    const page = setup(fake, [selected('Decision_1', 'decision', 'Tarif')])
    const panel = () => screen.getByRole('region', { name: /^Propriétés de / })
    const names = within(panel()).getAllByRole('button', { name: /^Modifier / }).map((b) => b.getAttribute('aria-label'))
    expect(names).toEqual(['Modifier Nom', 'Modifier Description', 'Modifier Type de donnée', 'Modifier Question', 'Modifier Réponses admises'])
    const user = userEvent.setup()
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Nom' }))
    const box = within(panel()).getByRole('textbox', { name: 'Nom' })
    await user.tripleClick(box)
    await user.keyboard('Tarif client{Enter}')
    // Une seule écriture pour toute la saisie (retenue `WRITE_DELAY`) : un seul pas d'annulation.
    await waitFor(() => expect(fake.writes).toEqual([['element', 'Decision_1', { nom: 'Tarif client' }]]))
    page.changed()
    expect(within(panel()).getByRole('button', { name: 'Modifier Nom' })).toHaveTextContent('Tarif client')
  })

  it('le type de donnée se choisit dans la liste du composant', async () => {
    const fake = new FakeModel()
    setup(fake, [selected('Decision_1', 'decision', 'Tarif')])
    const panel = screen.getByRole('region', { name: 'Propriétés de Tarif' })
    const user = userEvent.setup()
    await user.click(within(panel).getByRole('button', { name: 'Modifier Type de donnée' }))
    await user.click(within(panel).getByRole('button', { name: /^Types du modèle/ }))
    await user.click(within(panel).getByRole('option', { name: 'tMontant' }))
    expect(fake.writes).toEqual([['element', 'Decision_1', { typeDonnee: 'tMontant' }]])
  })

  it('référence d’une Input Data : une liste des objets admis ; le choix renomme l’élément (critère 3)', async () => {
    const fake = new FakeModel()
    const page = setup(fake, [selected('Input_1', 'inputData', 'Client')])
    const panel = () => screen.getByRole('region', { name: /^Propriétés de / })
    const user = userEvent.setup()
    await user.click(await within(panel()).findByRole('button', { name: 'Modifier Objet de la cartographie' }))
    expect(calls.some((c) => c.endsWith('/decisions/DMN-REMISE/rattachables?element=inputData'))).toBe(true)
    await user.type(within(panel()).getByLabelText('Filtrer : Objet de la cartographie'), 'pan')
    await user.click(within(panel()).getByRole('option', { name: 'Panier' }))
    expect(fake.writes).toEqual([['reference', 'Input_1', { cle: 'OBJ-PANIER', type: 'document-metier', nom: 'Panier' }]])
    page.changed()
    expect(within(panel()).getByRole('button', { name: 'Modifier Nom' })).toHaveTextContent('Panier')
  })

  it('aucun objet admis : un message explicite, pas de champ libre (critère 3)', async () => {
    attachable = []
    setup(new FakeModel(), [selected('Input_1', 'inputData', 'Client')])
    expect(await screen.findByText('Aucun objet de la cartographie ne peut être rattaché à cet élément.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Modifier Objet de la cartographie' })).not.toBeInTheDocument()
  })

  it('référence d’une décision : la liste de sa nature (critère 9)', async () => {
    setup(new FakeModel(), [selected('Decision_1', 'decision', 'Tarif')])
    expect(await screen.findByRole('button', { name: 'Modifier Objet de la cartographie' })).toBeInTheDocument()
    expect(calls.some((c) => c.endsWith('rattachables?element=decision'))).toBe(true)
  })

  it('langage d’expression : B-FEEL choisi par son libellé, relu après modification (critère 4)', async () => {
    const fake = new FakeModel()
    const page = setup(fake)
    const panel = () => screen.getByRole('region', { name: 'Propriétés du modèle' })
    const user = userEvent.setup()
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Langage d’expression' }))
    await user.click(within(panel()).getByRole('radio', { name: 'B-FEEL' }))
    expect(fake.writes).toEqual([['model', { langageExpression: BFEEL }]])
    page.changed()
    expect(within(panel()).getByRole('button', { name: 'Modifier Langage d’expression' })).toHaveTextContent('B-FEEL')
  })

  it('désélection : retour aux propriétés du modèle (critère 5)', () => {
    const page = setup(new FakeModel(), [selected('Decision_1', 'decision', 'Tarif')])
    expect(screen.getByRole('region', { name: 'Propriétés de Tarif' })).toBeInTheDocument()
    page.changed([])
    expect(screen.getByRole('region', { name: 'Propriétés du modèle' })).toBeInTheDocument()
  })

  it('sélection multiple : leur nombre, sans édition (critère 6)', () => {
    setup(new FakeModel(), [selected('Decision_1', 'decision', 'Tarif'), selected('Input_1', 'inputData', 'Client')])
    expect(screen.getByRole('heading', { name: '2 éléments sélectionnés' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
  })

  it('nom vide refusé : message, valeur précédente rétablie, rien d’écrit (critère 7)', async () => {
    const fake = new FakeModel()
    setup(fake, [selected('Decision_1', 'decision', 'Tarif')])
    const panel = () => screen.getByRole('region', { name: 'Propriétés de Tarif' })
    const user = userEvent.setup()
    await user.click(within(panel()).getByRole('button', { name: 'Modifier Nom' }))
    await user.clear(within(panel()).getByRole('textbox', { name: 'Nom' }))
    await user.keyboard('{Enter}')
    expect(await within(panel()).findByText(/Valeur refusée par l’éditeur : valeur_invalide/)).toBeInTheDocument()
    expect(fake.writes).toEqual([])
    await waitFor(() => expect(within(panel()).getByRole('button', { name: 'Modifier Nom' })).toHaveTextContent('Tarif'))
  })

  it('lecture seule : les valeurs, sans édition (critère 8)', () => {
    setup(new FakeModel(), [selected('Decision_1', 'decision', 'Tarif')], true)
    const panel = screen.getByRole('region', { name: 'Propriétés de Tarif' })
    expect(within(panel).getByText('Quel tarif ?')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: /^Modifier / })).not.toBeInTheDocument()
  })

  it('Ctrl+Z dans le composant : la grille relit et montre l’ancienne valeur (critère 10)', () => {
    const fake = new FakeModel()
    const page = setup(fake, [selected('Decision_1', 'decision', 'Tarif')])
    // Ce que fait une annulation : le modèle revient en arrière et `urban-dmn-change` part.
    fake.elements.Decision_1 = { ...fake.elements.Decision_1!, question: 'Ancienne question' }
    page.changed()
    expect(screen.getByRole('button', { name: 'Modifier Question' })).toHaveTextContent('Ancienne question')
  })
})
