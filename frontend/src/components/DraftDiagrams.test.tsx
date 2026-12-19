import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it } from 'vitest'
import '../i18n'
import type { DraftObjectItem } from '../apiClient'
import { readDraftView, writeDraftView } from '../draftView'
import { DraftDiagrams, diagramOf } from './DraftDiagrams'

// Publication : « Consulter » sur chaque document de diagramme modifié (ticket 9ef5b36e). Le
// bouton ouvre l'écran habituel du diagramme dans un nouvel onglet, sur le contenu du
// brouillon ; la page de publication reste telle quelle. Documents abstraits et inventés.

function file(path: string, state: DraftObjectItem['state'] = 'modified'): DraftObjectItem {
  return { path, state, changed_upstream: false }
}

afterEach(() => {
  window.localStorage.clear()
  window.history.replaceState(null, '', '/')
})

describe('Consulter un diagramme du brouillon (ticket 9ef5b36e)', () => {
  it('reconnaît chaque genre de diagramme, et seulement eux', () => {
    expect(diagramOf('cartographie/modeles/vue-a.modele.yaml')).toMatchObject({ genre: 'modele', name: 'vue-a', to: '/cartographie/modeles/vue-a' })
    expect(diagramOf('cartographie/modeles/vue-a.graphique.yaml')?.to).toBe('/cartographie/modeles/vue-a')
    // Séquence, processus et décision s'ouvrent par leur clé, le nom du fichier en majuscules.
    expect(diagramOf('cartographie/sequences/seq-b.mmd')).toMatchObject({ name: 'SEQ-B', to: '/cartographie/sequences/SEQ-B' })
    expect(diagramOf('cartographie/sequences/seq-b.extend.yaml')?.to).toBe('/cartographie/sequences/SEQ-B')
    expect(diagramOf('cartographie/processus/proc-c.bpmn')?.to).toBe('/cartographie/processus/PROC-C')
    expect(diagramOf('cartographie/decisions/dec-d.dmn')?.to).toBe('/cartographie/decisions/DEC-D')
    expect(diagramOf('domaines/dom-e.class.yaml')?.to).toBe('/domaines/dom-e?vue=diagramme')
    expect(diagramOf('domaines/dom-e.diag-f.diagram.class.yaml')?.to).toBe('/domaines/dom-e?vue=diagramme&diagramme=diag-f')
    expect(diagramOf('domaines/dom-e.set-g.class.yaml')?.to).toBe('/domaines/dom-e?vue=diagramme&dataset=set-g')
    for (const other of [
      'cartographie/objets/application/app-a.yaml',
      'cartographie/types/application.schema.yaml',
      'domaines/dom-e.domain.yaml',
      'domaines/dom-e.set-g.dataset.yaml',
      'sources/s/assets/x.schema.yaml',
      'cartographie/modeles/sous/vue.modele.yaml',
      'cartographie/modeles/Vue..modele.yaml',
    ]) {
      expect(diagramOf(other)).toBeNull()
    }
  })

  it('un bouton par document de diagramme, qui ouvre son écran sur le contenu du brouillon', () => {
    render(
      <MemoryRouter>
        <DraftDiagrams
          spaceId="s1"
          files={[
            file('cartographie/modeles/vue-a.modele.yaml'),
            file('cartographie/modeles/vue-a.graphique.yaml'),
            file('cartographie/sequences/seq-b.mmd', 'created'),
            file('cartographie/objets/application/app-a.yaml'),
            file('cartographie/decisions/dec-d.dmn', 'deleted'),
          ]}
        />
      </MemoryRouter>,
    )
    const links = screen.getAllByRole('link', { name: /Consulter/ })
    expect(links).toHaveLength(2)
    expect(links[0]).toHaveAttribute('href', '/cartographie/modeles/vue-a?espace=s1&brouillon=1')
    expect(links[0]).toHaveAttribute('target', '_blank')
    const rows = screen.getAllByRole('listitem')
    expect(within(rows[1]).getByText('SEQ-B')).toBeInTheDocument()
    expect(links[1]).toHaveAttribute('href', '/cartographie/sequences/SEQ-B?espace=s1&brouillon=1')
    // Un document supprimé n'a plus de contenu à consulter ; un objet n'est pas un diagramme.
    expect(screen.queryByText('DEC-D')).toBeNull()
    expect(screen.queryByText('app-a')).toBeNull()
  })

  it('aucun diagramme : rien n’apparaît', () => {
    const { container } = render(
      <MemoryRouter>
        <DraftDiagrams spaceId="s1" files={[file('cartographie/objets/application/app-a.yaml')]} />
      </MemoryRouter>,
    )
    expect(container).toBeEmptyDOMElement()
  })

  it('l’onglet ouvert par « Consulter » lit le brouillon, même en vue publiée', () => {
    writeDraftView('b1', 'published')
    expect(readDraftView('b1')).toBe('published')
    window.history.replaceState(null, '', '/cartographie/modeles/vue-a?brouillon=1')
    expect(readDraftView('b1')).toBe('merged')
  })
})
