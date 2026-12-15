import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import '../i18n'
import type { RawContractDetail, RawContractObject, RawContractOperation } from '../apiClient'
import { ContractReadableView } from './RawContractPage'

// Ticket 407d6b87 (Gael, 15/12/2026) : dans le chemin des informations, seul l'objet
// envoyé à gauche ; le modèle juste sous le graphe ; les énumérations reconnues et
// leurs choix listés à droite ; un type simple montré à droite, sans modèle.
// Exemple d'une librairie : un Livre envoyé, qui cite un Auteur et un Format (énumération).

type Shape = RawContractObject['shape']
const ref = (name: string): Shape => ({ kind: 'ref', name, file: '' })
const text: Shape = { kind: 'type', type: 'string' }

function obj(name: string, props: [string, Shape][], extra: Partial<RawContractObject> = {}): RawContractObject {
  return {
    name,
    file: '',
    description: '',
    shape: { kind: 'object', fields: props.map(([n]) => n) },
    extends: [],
    properties: props.map(([n, schema]) => ({ name: n, required: false, description: '', schema })),
    ...extra,
  }
}

const FORMATS = ['Poche', 'Broche', 'Relie', 'Numerique', 'Audio', 'Coffret', 'Collector']

const OP: RawContractOperation = {
  method: 'POST',
  path: '/livres',
  summary: '',
  description: '',
  operation_id: '',
  tags: [],
  deprecated: false,
  parameters: [],
  body: { required: true, description: '', schema: ref('Livre') },
  responses: [
    { code: '201', description: 'enregistré', schema: ref('Recu') },
    { code: '200', description: 'déjà connu', schema: ref('Catalogue') },
  ],
}

const VIEW: NonNullable<RawContractDetail['readable']> = {
  openapi: '3.0.3',
  title: 'Librairie',
  version: '1.0',
  description: '',
  servers: [],
  operations: [OP],
  objects: ['Livre', 'Auteur', 'Format', 'Recu', 'Catalogue', 'Rayon', 'Inventaire'].map((name) => ({ name, file: '' })),
  schemas: {
    Livre: obj('Livre', [
      ['titre', text],
      ['auteur', ref('Auteur')],
      ['format', ref('Format')],
    ]),
    Auteur: obj('Auteur', [['nom', text]]),
    // Énumération lue dans le code : sa forme s'arrête à quelques valeurs, ses choix sont tous là.
    Format: {
      ...obj('Format', []),
      shape: { kind: 'type', type: 'string', enum: FORMATS.slice(0, 3) },
      choices: [
        { name: 'Poche', value: 1 },
        { name: 'Broche', value: 2, description: 'Couverture souple.' },
        ...FORMATS.slice(2).map((name) => ({ name })),
      ],
    },
    // Objet simple : du texte et une énumération, aucun objet imbriqué.
    Recu: obj('Recu', [
      ['numero', text],
      ['format', ref('Format')],
    ]),
    // Réponse 200 : un objet qui en cite un autre, lui-même avec des propriétés.
    Catalogue: obj('Catalogue', [['rayon', ref('Rayon')]]),
    Rayon: obj('Rayon', [['nom', text]]),
    Inventaire: obj('Inventaire', [['total', { kind: 'type', type: 'integer' }]]),
  },
}

function renderView() {
  render(<ContractReadableView view={VIEW} onOpenObject={vi.fn()} />)
  return screen.getByRole('img', { name: 'Graphe de l’action /livres' })
}

const panel = () => screen.getByRole('complementary', { name: 'Propriétés de l’objet choisi' })

describe('Lecture facile : chemin des informations et modèle (ticket 407d6b87)', () => {
  it('à gauche, seul l’objet envoyé, quelle que soit la profondeur ; ce qu’il cite reste un objet de l’action', async () => {
    const graph = renderView()
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Profondeur' }), '3')
    expect(within(graph).getByRole('button', { name: 'Livre' })).toBeInTheDocument()
    expect(within(graph).queryByRole('button', { name: 'Auteur' })).not.toBeInTheDocument()
    // Auteur n'est cité que par le corps : il n'est pas non plus dans la liste du bas.
    const others = screen.getByText('Les autres objets du contrat').closest('section') as HTMLElement
    expect(within(others).getByRole('button', { name: 'Inventaire' })).toBeInTheDocument()
    expect(within(others).queryByRole('button', { name: 'Auteur' })).not.toBeInTheDocument()
  })

  it('une énumération se dessine comme une liste de choix', async () => {
    const graph = renderView()
    // À droite, la réponse 201 déplie Recu, qui cite Format.
    const format = within(graph).getByRole('button', { name: 'Format' })
    expect(format).toHaveClass('oas-tone-enum')
    expect(format.textContent).toContain('liste de choix · 7')
    expect(within(graph).getByRole('button', { name: 'Recu' })).not.toHaveClass('oas-tone-enum')
  })

  it('un objet avec des objets imbriqués ouvre son modèle juste sous le graphe', async () => {
    const graph = renderView()
    await userEvent.click(within(graph).getByRole('button', { name: 'Livre' }))
    const model = screen.getByRole('img', { name: 'Modèle : Livre' })
    expect(within(model).getByRole('button', { name: 'Format' })).toHaveClass('oas-tone-enum')
    expect(within(model).getByRole('button', { name: 'Auteur' })).toHaveClass('oas-tone-')
    // Ordre : graphe de l'action, modèle, puis le détail en mots.
    const give = screen.getByRole('heading', { name: 'Ce que tu donnes' })
    expect(graph.compareDocumentPosition(model) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(model.compareDocumentPosition(give) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    // La liste des autres objets reste en bas ; le bouton ferme le modèle.
    expect(screen.getByText('Les autres objets du contrat')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Fermer ce modèle' }))
    expect(screen.queryByRole('img', { name: 'Modèle : Livre' })).not.toBeInTheDocument()
  })

  it('à droite, une propriété qui cite une énumération dit son type et ses premières valeurs', async () => {
    const graph = renderView()
    await userEvent.click(within(graph).getByRole('button', { name: 'Livre' }))
    const format = within(panel()).getByText('format').closest('li') as HTMLElement
    expect(format.textContent).toContain('un choix dans la liste Format : Poche, Broche, Relie, Numerique, Audio … (+2)')
    expect(format.textContent).not.toContain('l’objet')
  })

  it('une énumération choisie montre tous ses choix, avec valeur et description', async () => {
    const graph = renderView()
    await userEvent.click(within(graph).getByRole('button', { name: 'Format' }))
    expect(screen.queryByRole('img', { name: /^Modèle :/ })).not.toBeInTheDocument()
    expect(within(panel()).getByText('Liste de choix')).toBeInTheDocument()
    expect(within(panel()).getByText(/7 choix possibles — valeurs : du texte/)).toBeInTheDocument()
    const list = within(panel()).getByRole('list', { name: 'Les choix de la liste' })
    const items = within(list).getAllByRole('listitem')
    expect(items.map((li) => li.querySelector('strong')?.textContent)).toEqual(FORMATS)
    expect(items[1].textContent).toContain('= 2')
    expect(items[1].textContent).toContain('Couverture souple.')
    expect(items[6].textContent).toBe('Collector')
  })

  it('un objet simple ne déplie pas de modèle : ses propriétés à droite', async () => {
    const graph = renderView()
    await userEvent.click(within(graph).getByRole('button', { name: 'Recu' }))
    expect(screen.queryByRole('img', { name: /^Modèle :/ })).not.toBeInTheDocument()
    expect(within(panel()).getByRole('heading', { name: 'Recu' })).toBeInTheDocument()
    expect(within(panel()).getByText('numero')).toBeInTheDocument()
  })

  it('une réponse qui renvoie un objet simple : la réponse puis ses propriétés, sans modèle', async () => {
    const graph = renderView()
    await userEvent.click(within(graph).getByRole('button', { name: 'C’est créé' }))
    expect(screen.queryByRole('img', { name: /^Modèle :/ })).not.toBeInTheDocument()
    expect(within(panel()).getByText('enregistré')).toBeInTheDocument()
    expect(within(panel()).getByRole('heading', { name: 'Recu' })).toBeInTheDocument()
    expect(within(panel()).getByText('numero')).toBeInTheDocument()
    // Une réponse dont l'objet a des objets imbriqués ouvre toujours le modèle.
    await userEvent.click(within(graph).getByRole('button', { name: 'Ça a marché' }))
    expect(screen.getByRole('img', { name: 'Modèle : Ça a marché (200)' })).toBeInTheDocument()
    expect(within(panel()).queryByRole('heading', { name: 'Catalogue' })).not.toBeInTheDocument()
  })

  it('le corps : un objet avec des objets imbriqués ouvre le modèle du corps', async () => {
    const graph = renderView()
    await userEvent.click(within(graph).getByRole('button', { name: 'Voir le corps de cette action' }))
    expect(screen.getByRole('img', { name: 'Le corps de la méthode POST /livres' })).toBeInTheDocument()
  })
})
