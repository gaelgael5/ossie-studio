import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { ImportReport } from './ImportReport'
import type { ImportTrial } from '../apiClient'

const BASE: ImportTrial = { ok: true, template_problems: [], lines: 1, new: 1, deleted: 2, errors: 0 }
const CITING = [
  { slug: 'commandes', name: 'commandes', objects: ['communique/ORD-0001'] },
  { slug: 'flux', name: 'Flux applicatifs', objects: ['communique/ORD-0001', 'communique/ORD-0002'] },
]

function show(report: ImportTrial, after = false) {
  render(
    <MemoryRouter>
      <ImportReport report={report} after={after} />
    </MemoryRouter>,
  )
}

describe('Import : modèles qui citent un objet supprimé (ticket c2639308)', () => {
  it('l’aperçu nomme chaque modèle, son lien et les objets supprimés qu’il cite', () => {
    show({ ...BASE, models_citing: CITING })
    const note = screen.getByRole('note', { name: 'Modèles qui citent un objet supprimé' })
    expect(note).toHaveTextContent('2 modèles citent un objet que cet import va supprimer')
    expect(screen.getByRole('link', { name: 'Flux applicatifs' })).toHaveAttribute('href', '/cartographie/modeles/flux')
    expect(note).toHaveTextContent('objets : communique/ORD-0001, communique/ORD-0002')
  })

  it('après l’import, le message est au passé et renvoie vers la réparation', () => {
    show({ ...BASE, models_citing: CITING.slice(0, 1) }, true)
    const note = screen.getByRole('note', { name: 'Modèles qui citent un objet supprimé' })
    expect(note).toHaveTextContent('1 modèle citait un objet que cet import a supprimé')
    expect(note).toHaveTextContent('Retirer les éléments disparus et enregistrer')
  })

  it('aucun modèle concerné : aucun avertissement', () => {
    show({ ...BASE, models_citing: [] })
    expect(screen.queryByRole('note', { name: 'Modèles qui citent un objet supprimé' })).not.toBeInTheDocument()
  })
})
