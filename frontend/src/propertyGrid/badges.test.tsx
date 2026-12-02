import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { contrast } from '../cartographie/tagPalette'
import { DisplayIcons, badgeTextColor } from './display'
import { DisplaySettingsDialog } from './DisplaySettingsDialog'
import { PropertySheet } from './PropertySheet'
import { sheetUiSchema } from './uischema'
import { CompactValue, GridValue } from './valueKinds'
import type { PropertySettings } from './valueKinds'

// Ticket 6baab99c : choisir le rendu (icône + texte, badge, icône dans un badge), un badge
// par valeur, dans les grilles et les listes.

const ICONS = { alerte: { label: 'Alerte', svg: 'M1 1h22v22H1z' }, java: { label: 'Java', svg: 'M2 2h4' }, python: { label: 'Python', svg: 'M3 3h4' } }
const STATUT = { type: 'string', enum: ['actif', 'obsolete', 'en_projet'] }
const BADGE: PropertySettings = { affichage: { rendu: 'badge', valeurs: { obsolete: { couleur: '#c62828' }, actif: { couleur: '#f6d365' } } } }

function badges(container: Element) {
  return Array.from(container.querySelectorAll('.pv-badge')) as HTMLElement[]
}

afterEach(() => vi.restoreAllMocks())

describe('Badges colorés par valeur (ticket 6baab99c)', () => {
  it('critères 1 et 2 : pastille de la couleur réglée, texte clair ou foncé lisible', () => {
    const { container } = render(
      <>
        <GridValue schema={STATUT} value="obsolete" settings={BADGE} />
        <GridValue schema={STATUT} value="actif" settings={BADGE} />
      </>,
    )
    const [red, yellow] = badges(container)
    expect(red).toHaveTextContent('obsolete')
    expect(red.style.background).toBe('rgb(198, 40, 40)')
    expect(red).toHaveClass('text-light')
    expect(yellow).toHaveClass('text-dark')
    // Le texte choisi a toujours un contraste d'au moins 4,5:1.
    for (const color of ['#c62828', '#f6d365', '#808080', '#767676', '#2e7d32', '#1565c0', '#ffeb3b', '#000000', '#ffffff']) {
      expect(contrast(color, badgeTextColor(color))).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('critère 3 : liste en « icône dans un badge » : un badge par valeur, avec son icône', () => {
    const tech = { type: 'array', items: { type: 'string', enum: ['java', 'python', 'go'] } }
    const settings = { affichage: { rendu: 'icone_badge', valeurs: { java: { icone: 'java', couleur: '#1565c0' }, python: { icone: 'python', couleur: '#2e7d32' } } } }
    const { container } = render(
      <DisplayIcons icons={ICONS}>
        <GridValue schema={tech} value={['java', 'python']} settings={settings} />
      </DisplayIcons>,
    )
    expect(badges(container).map((b) => b.querySelector('.pv-badge-label')?.textContent)).toEqual(['java', 'python'])
    expect(screen.getByRole('img', { name: 'Java' })).toHaveAttribute('fill', 'currentColor')
    expect(screen.getByRole('img', { name: 'Python' })).toBeInTheDocument()
  })

  it('critère 4 : valeur sans règle, badge neutre ; hors de la liste, badge neutre avec avertissement', () => {
    const { container } = render(
      <>
        <GridValue schema={STATUT} value="en_projet" settings={BADGE} />
        <GridValue schema={STATUT} value="perime" settings={BADGE} />
      </>,
    )
    const [plain, outside] = badges(container)
    expect(plain).toHaveClass('neutral')
    expect(within(plain).queryByRole('img')).toBeNull()
    expect(outside).toHaveClass('neutral')
    expect(within(outside).getByRole('img', { name: 'Valeur hors de la liste' })).toBeInTheDocument()
  })

  it('liste compacte : les badges qui tiennent, puis « +N », la liste complète en infobulle', () => {
    vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockImplementation(function (this: HTMLElement) {
      return this.classList.contains('pv-display-list') ? this.children.length * 50 : 0
    })
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (this: HTMLElement) {
      return this.classList.contains('pv-display-list') ? 120 : 0
    })
    const tech = { type: 'array', items: { type: 'string', enum: ['java', 'python', 'go'] } }
    const settings = { affichage: { rendu: 'badge', valeurs: {} } }
    const { container } = render(<CompactValue schema={tech} value={['java', 'python', 'go']} settings={settings} />)
    const list = container.querySelector('.pv-display-list.compact') as HTMLElement
    expect(badges(list).map((b) => b.textContent)).toEqual(['java', '+2'])
    expect(list).toHaveAttribute('title', 'java, python, go')
  })

  it('édition : les valeurs dans le rendu réglé, un choix ; plusieurs pour une liste', async () => {
    const onChange = vi.fn()
    function Sheet() {
      const [data, setData] = useState<Record<string, unknown>>({ statut: 'actif', tags: ['java'] })
      return (
        <PropertySheet
          schema={{ type: 'object', properties: { statut: STATUT, tags: { type: 'array', items: { type: 'string', enum: ['java', 'python'] } } } }}
          uischema={sheetUiSchema([{ label: null, names: ['statut', 'tags'] }])}
          data={data}
          saved={{ statut: 'actif', tags: ['java'] }}
          readOnly={false}
          label="Fiche"
          settings={{ statut: BADGE, tags: { affichage: { rendu: 'badge', valeurs: { python: { couleur: '#2e7d32' } } } } }}
          onChange={(next) => {
            setData(next)
            onChange(next)
          }}
        />
      )
    }
    render(<Sheet />)
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Modifier statut' }))
    const group = screen.getByRole('radiogroup', { name: 'statut' })
    expect(within(group).getByRole('radio', { name: 'obsolete' }).querySelector('.pv-badge')).toHaveClass('text-light')
    await user.click(within(group).getByRole('radio', { name: 'obsolete' }))
    expect(onChange).toHaveBeenLastCalledWith({ statut: 'obsolete', tags: ['java'] })
    await user.click(screen.getByRole('button', { name: 'Modifier tags' }))
    await user.click(within(screen.getByRole('group', { name: 'tags' })).getByRole('button', { name: 'python' }))
    expect(onChange).toHaveBeenLastCalledWith({ statut: 'obsolete', tags: ['java', 'python'] })
  })

  it('fenêtre : rendu « Badge », une couleur sans icône, aperçu, puis réglage appliqué', async () => {
    const onApply = vi.fn()
    render(
      <DisplaySettingsDialog
        title="Affichage de « statut »"
        hint="…"
        values={['actif', 'obsolete', 'en_projet'].map((value) => ({ value, hint: '' }))}
        display={undefined}
        source={{ icons: Object.entries(ICONS).map(([code, i]) => ({ code, ...i })), canCreateIcons: false }}
        schema={STATUT}
        readOnly={false}
        onApply={onApply}
        onClose={() => undefined}
      />,
    )
    const user = userEvent.setup()
    // En « icône + texte », la couleur attend une icône.
    expect(screen.getByLabelText('Couleur de obsolete')).toBeDisabled()
    await user.click(screen.getByRole('radio', { name: 'Badge' }))
    fireEvent.input(screen.getByLabelText('Couleur de obsolete'), { target: { value: '#c62828' } })
    const row = screen.getByLabelText('Couleur de obsolete').closest('tr') as HTMLElement
    expect(row.querySelector('.pv-badge')).toHaveClass('text-light')
    await user.click(screen.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith({ rendu: 'badge', valeurs: { obsolete: { couleur: '#c62828' } } })
  })
})
