import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import css from '../styles.css?raw'
import { PlantUmlClassDiagram } from './PlantUmlClassDiagram'
import { convertPlantUml } from '../urbanClass'

// Ticket B11 : un avertissement qui cite une ligne non reconnue très longue, sans espace,
// ne doit pas élargir la page. La liste des avertissements porte la classe dont la règle
// CSS renvoie à la ligne un mot de n'importe quelle longueur. Le composant urban-class
// (conversion et dessin) est doublé.
vi.mock('../urbanClass', () => ({ convertPlantUml: vi.fn() }))
vi.mock('./ClassDiagram', () => ({ ClassDiagram: () => <div data-testid="dessin" /> }))

/** Les déclarations de la règle CSS dont le sélecteur cite `selector`. */
function declarationsOf(selector: string): string[] {
  const rules = [...css.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)]
  return rules
    .filter(([, selectors]) => selectors.split(',').some((one) => one.trim() === selector))
    .flatMap(([, , body]) => body.split(';').map((declaration) => declaration.trim().replace(/\s+/g, ' ')))
}

describe('PlantUmlClassDiagram : avertissement très long', () => {
  it('rend un avertissement de 200 000 caractères dans la liste qui renvoie à la ligne', async () => {
    const message = `construction non reconnue : « A${'.'.repeat(200_000)} »`
    vi.mocked(convertPlantUml).mockResolvedValue({
      mermaid: 'classDiagram\n  class Livre\n',
      warnings: [{ code: 'PLANTUML_UNSUPPORTED', message, line: 3 }],
    } as Awaited<ReturnType<typeof convertPlantUml>>)
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <PlantUmlClassDiagram text="@startuml\nclass Livre\n@enduml\n" label="Livre" />
      </QueryClientProvider>,
    )
    expect(await screen.findByTestId('dessin')).toBeInTheDocument()
    const item = screen.getByRole('listitem')
    expect(item.textContent).toContain(message)
    expect(item.closest('ul')).toHaveClass('raw-diagram-warnings')
  })

  it('les listes d’avertissements renvoient à la ligne un mot sans espace', () => {
    for (const selector of ['.raw-diagram-warnings', '.carto-import-warnings']) {
      expect(declarationsOf(selector), selector).toContain('overflow-wrap: anywhere')
    }
  })
})
