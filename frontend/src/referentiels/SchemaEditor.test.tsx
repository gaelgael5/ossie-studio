import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SchemaEditor from './SchemaEditor'
import { PICKED_ATTRIBUTE } from './fieldPicker'
import type { RefModel } from './modelRules'

// Monaco ne se charge pas sous jsdom : l'éditeur YAML est remplacé par un champ.
vi.mock('./monaco', () => ({}))
vi.mock('./YamlEditor', () => ({
  default: ({ value }: { value: string }) => <textarea aria-label="Éditeur YAML" value={value} readOnly />,
}))

// L'éditeur visuel est le vrai (jsonjoy-builder) : la sélection d'une propriété se lit
// dans son rendu (ticket 053d7451).
const MODEL: RefModel = {
  type: 'object',
  properties: {
    date_de_debut: { type: 'string', format: 'date' },
    adresse: { type: 'object', properties: { ville: { type: 'string' } } },
  },
}

function renderEditor(props: { inspector?: React.ReactNode; picked?: string | null; onPick?: (name: string) => void } = {}) {
  return render(
    <SchemaEditor
      path="cartographie/types/t.schema.yaml"
      text="type: object"
      parsed={{ ok: true, model: MODEL }}
      readOnly={false}
      onVisual={() => undefined}
      onYaml={() => undefined}
      yamlActions={<button type="button" className="btn btn-sm">Copier</button>}
      {...props}
    />,
  )
}

afterEach(() => {
  localStorage.clear()
})

describe('partie droite : onglets « Inspecteur » et « YAML » (ticket 053d7451)', () => {
  it('deux onglets ; « YAML » montre l’éditeur actuel et « Copier » (critère 1)', async () => {
    renderEditor({ inspector: <p>réglages</p> })
    const tabs = screen.getByRole('tablist', { name: 'Partie droite' })
    expect(within(tabs).getAllByRole('tab').map((t) => t.textContent)).toEqual(['Inspecteur', 'YAML'])
    expect(screen.getByText('réglages')).toBeInTheDocument()
    await userEvent.setup().click(within(tabs).getByRole('tab', { name: 'YAML' }))
    expect(await screen.findByLabelText('Éditeur YAML')).toHaveValue('type: object')
    expect(screen.getByRole('button', { name: 'Copier' })).toBeInTheDocument()
    expect(screen.queryByText('réglages')).not.toBeInTheDocument()
  })

  it('l’onglet choisi est retenu d’une visite à l’autre', async () => {
    const first = renderEditor({ inspector: <p>réglages</p> })
    await userEvent.setup().click(screen.getByRole('tab', { name: 'YAML' }))
    first.unmount()
    renderEditor({ inspector: <p>réglages</p> })
    expect(screen.getByRole('tab', { name: 'YAML' })).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByLabelText('Éditeur YAML')).toBeInTheDocument()
  })

  it('sans Inspecteur (Référentiels) : pas d’onglets, le YAML seul', async () => {
    renderEditor()
    expect(screen.queryByRole('tablist', { name: 'Partie droite' })).not.toBeInTheDocument()
    expect(await screen.findByLabelText('Éditeur YAML')).toBeInTheDocument()
  })
})

describe('sélection d’une propriété dans la liste (ticket 053d7451)', () => {
  it('un clic dans la carte d’une propriété la choisit ; la carte porte le trait de sélection', async () => {
    const onPick = vi.fn()
    const { rerender } = renderEditor({ inspector: <p>réglages</p>, onPick })
    const user = userEvent.setup()
    await user.click(screen.getAllByText('date_de_debut')[0])
    expect(onPick).toHaveBeenLastCalledWith('date_de_debut')
    rerender(
      <SchemaEditor
        path="cartographie/types/t.schema.yaml"
        text="type: object"
        parsed={{ ok: true, model: MODEL }}
        readOnly={false}
        onVisual={() => undefined}
        onYaml={() => undefined}
        inspector={<p>réglages</p>}
        picked="date_de_debut"
        onPick={onPick}
      />,
    )
    const marked = document.querySelectorAll(`[${PICKED_ATTRIBUTE}]`)
    expect(marked).toHaveLength(1)
    // Le clic sur le nom l'ouvre en saisie (jsonjoy-builder) : le trait reste sur sa carte.
    expect(within(marked[0] as HTMLElement).getByDisplayValue('date_de_debut')).toBeInTheDocument()
    expect(marked[0]).not.toHaveTextContent('adresse')
  })

  it('une sous-propriété désigne sa propriété de premier niveau', async () => {
    const onPick = vi.fn()
    renderEditor({ inspector: <p>réglages</p>, onPick })
    const user = userEvent.setup()
    // Déplier « adresse » montre « ville », dans la carte de son parent.
    const adresse = screen.getAllByText('adresse')[0].closest('[data-jsonjoy-slot="field-header"]')!
    await user.click(within(adresse as HTMLElement).getAllByRole('button')[0])
    expect(onPick).toHaveBeenLastCalledWith('adresse')
    onPick.mockClear()
    const ville = await screen.findAllByText('ville')
    await user.click(ville[0])
    expect(onPick).not.toHaveBeenCalledWith('ville')
  })
})
