import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import '../i18n'
import type { CartoCatalog, CartoObjectDetail, CartoRelationSide } from '../apiClient'
import { RelationsSection } from './CartoObjectPage'

// Ticket 14847b11 : filtre texte et filtre par type dans le panneau des relations.

function side(key: string, type: string, typeTitle: string, other: string): CartoRelationSide {
  return {
    key,
    ref: `${type}/${key}`,
    name: key,
    type,
    type_title: typeTitle,
    archimate: 'Flow',
    properties: {},
    other: { key: other.toUpperCase(), ref: `etape/${other.toUpperCase()}`, name: other, type_title: 'Étape', exists: true },
  } as CartoRelationSide
}

const DETAIL = {
  key: 'CH',
  ref: 'chaine/CH',
  name: 'Chaîne',
  type_title: 'Chaîne',
  relations: {
    outgoing: [side('R1', 'flux', 'Flux', 'Collecte'), side('R2', 'flux', 'Flux', 'Conception'), side('R3', 'sert', 'Sert', 'Livraison')],
    incoming: [side('R4', 'sert', 'Sert', 'Collecte centrale')],
  },
} as unknown as CartoObjectDetail

function renderPanel() {
  render(
    <MemoryRouter>
      <RelationsSection catalog={{ types: [] } as unknown as CartoCatalog} detail={DETAIL} onRelate={null} picked={null} onPick={() => {}} />
    </MemoryRouter>,
  )
}

const rows = () => screen.queryAllByRole('link').map((r) => r.getAttribute('aria-label'))

describe('Panneau des relations : filtres', () => {
  it('le texte filtre sur la relation et l’objet lié, sans accents ; les sections comptent les lignes affichées', async () => {
    renderPanel()
    expect(rows()).toHaveLength(4)
    const user = userEvent.setup()
    await user.type(screen.getByRole('searchbox', { name: 'Filtrer les relations…' }), 'COLL')
    expect(rows()).toEqual(['Flux Collecte', 'Sert Collecte centrale'])
    expect(screen.getByText('Sortantes · 1')).toBeInTheDocument()
    await user.clear(screen.getByRole('searchbox'))
    await user.type(screen.getByRole('searchbox'), 'zzz')
    expect(screen.getByText('Aucune relation ne correspond au filtre.')).toBeInTheDocument()
    expect(rows()).toHaveLength(0)
  })

  it('les types se choisissent et se combinent avec le texte ; rechoisir désélectionne', async () => {
    renderPanel()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Sert · 2' }))
    expect(rows()).toEqual(['Sert Livraison', 'Sert Collecte centrale'])
    await user.type(screen.getByRole('searchbox'), 'livr')
    expect(rows()).toEqual(['Sert Livraison'])
    await user.clear(screen.getByRole('searchbox'))
    await user.click(screen.getByRole('button', { name: 'Flux · 2' }))
    expect(rows()).toHaveLength(4)
    await user.click(screen.getByRole('button', { name: 'Sert · 2' }))
    expect(rows()).toEqual(['Flux Collecte', 'Flux Conception'])
  })
})
